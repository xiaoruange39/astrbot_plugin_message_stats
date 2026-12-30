"""
AstrBot 群发言统计插件
统计群成员发言次数,生成排行榜
"""

# 标准库导入
import asyncio
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Optional, Set

# AstrBot框架导入
from astrbot.api.event import filter, AstrMessageEvent
from astrbot.api.event.filter import EventMessageType
from astrbot.api.star import Context, Star, register, StarTools
from astrbot.api import logger

# 本地模块导入
from .utils.data_manager import DataManager
from .utils.image_generator import ImageGenerator, ImageGenerationError
from .utils.member_cache_manager import MemberCacheManager
from .utils.event_snapshot import (
    extract_group_message_snapshot,
    should_skip_emoji_reaction_event,
)
from .utils.message_content_store import extract_clean_message_text
from .utils.sticker_stats_store import extract_sticker_items_from_event
from .utils.qq_official_helper import (
    cache_official_author_profile,
    is_official_platform,
    official_author_profile,
    official_avatar_url,
)
from .utils.qq_title_helper import (
    resolve_aiocqhttp_clients,
    restore_qq_group_special_titles,
    snapshot_qq_group_original_titles,
)
from .utils.web_panel_mixin import WebPanelMixin
from .utils.stats_mixin import StatsMixin
from .utils.help_mixin import HelpMixin
from .utils.ranking_mixin import CUSTOM_DATE_RANK_MESSAGE_PATTERN, RankingMixin
from .utils.models import GroupInfo, PluginConfig, RankType, UserData
from .utils.exception_handlers import ExceptionConfig, exception_handler
from .utils.constants import (
    USER_NICKNAME_CACHE_TTL,
    GROUP_MEMBERS_CACHE_TTL as CACHE_TTL_SECONDS,
)


def _install_feature_methods(*feature_classes):
    """Attach split feature methods without adding framework-visible base classes."""

    def decorator(plugin_class):
        for feature_class in feature_classes:
            for name, value in vars(feature_class).items():
                if name.startswith("__"):
                    continue
                if name in plugin_class.__dict__:
                    raise RuntimeError(f"duplicate plugin method: {name}")
                setattr(plugin_class, name, value)
        return plugin_class

    return decorator


@register("astrbot_plugin_message_stats", "xiaoruange39", "群发言统计插件", "2.3.2")
@_install_feature_methods(WebPanelMixin, StatsMixin, RankingMixin, HelpMixin)
class MessageStatsPlugin(Star):
    """群发言统计插件
    
    该插件用于统计群组成员的发言次数,并生成多种类型的排行榜.
    支持自动监听群消息、手动记录、总榜/日榜/周榜/月榜/年榜等功能.
    
    主要功能:
        - 自动监听和记录群成员发言统计
        - 支持多种排行榜类型(总榜、日榜、周榜、月榜、年榜)
        - 提供图片和文字两种显示模式
        - 完整的配置管理系统
        - 权限控制和安全管理
        - 群成员昵称智能获取
        - 高效的缓存机制
        - 支持指令别名，方便用户使用
        
    排行榜指令别名:
        - 总榜: 发言榜 → 水群榜、B话榜、发言排行、排行榜、发言统计
        - 日榜: 今日发言榜 → 今日排行、日榜、今日发言排行、今日排行榜
        - 周榜: 本周发言榜 → 本周排行、周榜、本周发言排行、本周排行榜
        - 月榜: 本月发言榜 → 本月排行、月榜、本月发言排行、本月排行榜
        - 年榜: 本年发言榜 → 本年排行、年榜、本年发言排行、本年排行榜
        
    Attributes:
        data_manager (DataManager): 数据管理器,负责数据的存储和读取
        plugin_config (PluginConfig): 插件配置对象
        image_generator (ImageGenerator): 图片生成器,用于生成排行榜图片
        group_members_cache (TTLCache): 群成员列表缓存,5分钟TTL
        logger: 日志记录器
        initialized (bool): 插件初始化状态
        
    Example:
        >>> plugin = MessageStatsPlugin(context)
        >>> await plugin.initialize()
        >>> # 插件将自动开始监听群消息并记录统计
    """
    
    def __init__(self, context: Context, config: 'AstrBotConfig' = None):
        """初始化插件实例
        
        Args:
            context (Context): AstrBot上下文对象,包含插件运行环境信息
            config (AstrBotConfig): AstrBot配置的插件配置对象,通过Web界面设置
        """
        super().__init__(context)
        
        # 注册 plugin pages API
        context.register_web_api(
            "/astrbot_plugin_message_stats/stats",
            self.page_stats,
            ["GET"],
            "发言统计面板数据",
        )
        context.register_web_api(
            "/astrbot_plugin_message_stats/delete",
            self.page_delete,
            ["POST"],
            "删除群组发言数据",
        )
        context.register_web_api(
            "/astrbot_plugin_message_stats/chart",
            self.page_chart,
            ["GET"],
            "群组发言趋势图表数据",
        )
        context.register_web_api(
            "/astrbot_plugin_message_stats/fonts",
            self.page_fonts,
            ["GET"],
            "字体管理数据",
        )
        context.register_web_api(
            "/astrbot_plugin_message_stats/fonts/upload",
            self.page_font_upload,
            ["POST"],
            "上传字体文件",
        )
        context.register_web_api(
            "/astrbot_plugin_message_stats/fonts/select",
            self.page_font_select,
            ["POST"],
            "选择字体文件",
        )
        context.register_web_api(
            "/astrbot_plugin_message_stats/fonts/delete",
            self.page_font_delete,
            ["POST"],
            "删除字体文件",
        )

        self.logger = logger
        
        # 使用旧版 message_stats 数据目录，避免老用户升级后数据目录变化导致历史统计不可见
        data_dir = Path(StarTools.get_data_dir('message_stats'))
        
        # 初始化组件
        self.data_manager = DataManager(data_dir)
        
        # 使用AstrBot的标准配置系统
        self.config = config
        self.plugin_config = self._convert_to_plugin_config()
        self.image_generator = None
        
        # 群组unified_msg_origin映射表 - 用于主动消息发送
        self.group_unified_msg_origins = {}
        # unified_msg_origin持久化文件（重启后自动恢复）
        self._umo_file = Path(data_dir) / "unified_msg_origins.json"
        self._load_unified_msg_origins()
        
        # 群组名称持久化存储 (group_id -> group_name)
        # 由 _cache_group_name（有event时）写入，Web页面直接读取
        self._group_names_file = Path(data_dir) / "group_names.json"
        self._web_group_name_cache: Dict[str, str] = {}
        self._load_group_names()
        
        # ---------- 脏标记批量保存优化 ----------
        self._umo_dirty = False          # UMO 脏标记
        self._group_names_dirty = False  # 群名脏标记
        self._save_task: Optional[asyncio.Task] = None  # 后台保存任务
        
        # 成员缓存管理器 - 管理群成员列表/字典缓存
        # 使用分层缓存策略（群成员字典缓存 → API获取），
        # 并在API请求外层添加异步锁防止缓存击穿
        self.member_cache = MemberCacheManager(
            context,
            cache_ttl=CACHE_TTL_SECONDS,
            nickname_cache_ttl=USER_NICKNAME_CACHE_TTL
        )
        
        # 定时任务管理器 - 延迟初始化
        self.timer_manager = None
        from quart import jsonify
        self._jsonify = jsonify
        
        # 屏蔽用户/群聊的 set 缓存（避免每次比较都创建新列表）
        # 在 _convert_to_plugin_config() 之后初始化
        self._init_blocked_sets()
        
        # 里程碑目标 set 缓存
        self._milestone_set: Set[int] = set(getattr(self.plugin_config, 'milestone_targets', []))
        self._qq_title_reconcile_lock = asyncio.Lock()

    def _schedule_file_cleanup(self, file_path: str, delay_seconds: int = 300):
        if file_path:
            asyncio.create_task(self._cleanup_file_later(str(file_path), delay_seconds))

    async def _cleanup_file_later(self, file_path: str, delay_seconds: int):
        try:
            await asyncio.sleep(delay_seconds)
            if os.path.exists(file_path):
                os.unlink(file_path)
        except OSError as e:
            self.logger.warning(f"清理临时图片文件失败: {file_path}, 错误: {e}")

    def _convert_to_plugin_config(self) -> PluginConfig:
        """将AstrBot配置转换为插件配置对象"""
        try:
            # 如果没有配置，使用默认配置
            if not self.config:
                self.logger.info("没有配置，使用默认配置")
                return PluginConfig()
            
            # 确保config是字典类型
            config_dict = dict(self.config) if hasattr(self.config, 'items') else {}
            
            # 兼容处理：将Web面板中的 theme_switch_light_time / theme_switch_dark_time 
            # 合并到 theme_switch_times 字典中
            if 'theme_switch_light_time' in config_dict or 'theme_switch_dark_time' in config_dict:
                theme_times = config_dict.get('theme_switch_times', {})
                if isinstance(theme_times, dict):
                    if 'theme_switch_light_time' in config_dict:
                        theme_times['light'] = config_dict.pop('theme_switch_light_time')
                    if 'theme_switch_dark_time' in config_dict:
                        theme_times['dark'] = config_dict.pop('theme_switch_dark_time')
                    config_dict['theme_switch_times'] = theme_times
            
            # 兼容旧版独立定时配置，迁移为 template_list 保存结构
            if 'timer_tasks' not in config_dict and (
                config_dict.get('timer_enabled') or config_dict.get('timer_target_groups')
            ):
                config_dict['timer_tasks'] = [{
                    "__template_key": "rank_push",
                    "enabled": config_dict.get('timer_enabled', False),
                    "push_enabled": True,
                    "push_time": config_dict.get('timer_push_time', '09:00'),
                    "target_groups": config_dict.get('timer_target_groups', []),
                    "rank_type": config_dict.get('timer_rank_type', 'daily')
                }]

            # 自动融合迁移旧版独立「按群单独设置头衔风格」规则到统一群组配置与定时列表 timer_tasks
            legacy_group_styles = config_dict.get('llm_group_title_styles')
            if isinstance(legacy_group_styles, list) and legacy_group_styles:
                merged_tasks = list(config_dict.get('timer_tasks') or [])
                migrated_any = False
                for item in legacy_group_styles:
                    if not isinstance(item, dict):
                        continue
                    targets = item.get('target_groups') or item.get('group_ids') or []
                    if not targets:
                        continue
                    merged_tasks.append({
                        "__template_key": "group_override",
                        "rule_name": "迁移的群头衔风格规则",
                        "enabled": bool(item.get('enabled', True)),
                        "apply_to_all_groups": False,
                        "target_groups": targets,
                        "push_enabled": False,
                        "title_style": str(item.get('title_style', 'abstract') or 'abstract'),
                        "custom_prompt": str(item.get('custom_prompt', '') or ''),
                    })
                    migrated_any = True
                if migrated_any:
                    config_dict['timer_tasks'] = merged_tasks
                    config_dict['llm_group_title_styles'] = []
                    try:
                        if hasattr(self.config, '__setitem__'):
                            self.config['timer_tasks'] = merged_tasks
                            self.config['llm_group_title_styles'] = []
                    except Exception:
                        pass

            # 如果 llm_system_prompt 为空，回填默认提示词
            # 用户保存 Web 配置后空值会被持久化，升级时也不会被 schema 默认值覆盖
            if not config_dict.get('llm_system_prompt', ''):
                from .utils.llm_analyzer import DEFAULT_SYSTEM_PROMPT as default_prompt
                config_dict['llm_system_prompt'] = default_prompt
            
            # 兼容旧版 if_send_pic 配置迁移至 render_mode
            if 'render_mode' not in config_dict and 'if_send_pic' in config_dict:
                old_val = str(config_dict.get('if_send_pic', '')).strip()
                if old_val in ('文字', '0', 'false', 'off', 'no'):
                    config_dict['render_mode'] = 'text'
                else:
                    config_dict['render_mode'] = 'playwright'
            
            # 使用PluginConfig.from_dict()方法进行安全的配置转换
            config = PluginConfig.from_dict(config_dict)
            return config
        except Exception as e:
            self.logger.error(f"配置转换失败: {e}")
            self.logger.info("使用默认配置继续运行")
            return PluginConfig()
    
    # ========== 类常量定义 ==========
    
    # 排行榜数量限制常量（使用模块级常量）
    RANK_COUNT_MIN = 1
    MAX_RANK_COUNT = 100  # 最大排行榜显示人数，来源: constants.MAX_RANK_COUNT
    
    # 图片模式别名常量
    IMAGE_MODE_ENABLE_ALIASES = {'1', 'true', '开', 'on', 'yes'}
    IMAGE_MODE_DISABLE_ALIASES = {'0', 'false', '关', 'off', 'no'}
    
    async def _sync_onebot_groups_from_client(self, cqhttp, client, self_id_hint=None) -> int:
        """从已连接的 OneBot 客户端自动拉取所有 QQ 群列表，预热 UMO 与群名称缓存。"""
        try:
            meta = cqhttp.meta() if hasattr(cqhttp, "meta") and callable(cqhttp.meta) else None
            platform_id = str(getattr(meta, "id", "") or "aiocqhttp").strip()
            api_obj = getattr(client, "api", None)
            if not (api_obj and hasattr(api_obj, "call_action")):
                return 0
            extra_kwargs = {}
            if self_id_hint:
                try:
                    extra_kwargs["self_id"] = int(str(self_id_hint).strip())
                except ValueError:
                    pass
            elif isinstance(getattr(client, "_wsr_api_clients", None), dict) and client._wsr_api_clients:
                first_sid = str(next(iter(client._wsr_api_clients.keys())) or "").strip()
                if first_sid.isdigit():
                    extra_kwargs["self_id"] = int(first_sid)

            group_list = await api_obj.call_action("get_group_list", **extra_kwargs)
            if isinstance(group_list, dict) and isinstance(group_list.get("data"), list):
                group_list = group_list["data"]
            if not isinstance(group_list, list):
                return 0

            synced_groups = 0
            for grp in group_list:
                if not isinstance(grp, dict):
                    continue
                gid = str(grp.get("group_id", "") or "").strip()
                gname = str(grp.get("group_name", "") or "").strip()
                if not gid:
                    continue
                umo_val = f"{platform_id}:GroupMessage:{gid}"
                if gid not in self.group_unified_msg_origins:
                    self.group_unified_msg_origins[gid] = umo_val
                    self.group_unified_msg_origins[umo_val] = umo_val
                    self._umo_dirty = True
                    synced_groups += 1
                if gname:
                    self._remember_group_name(gid, gname)
            if synced_groups > 0:
                self.logger.info(
                    f"✅ 已从 OneBot 自动同步 {synced_groups} 个已存在 QQ 群的会话标识与群名"
                )
            return synced_groups
        except Exception as e:
            self.logger.debug(f"自动拉取 OneBot 群列表跳过: {e}")
            return 0

    @filter.on_astrbot_loaded()
    async def on_astrbot_loaded(self):
        """AstrBot 加载完成后注册戳一戳与 OneBot 反向 WS 连接就绪监听（仅 aiocqhttp 平台）"""
        try:
            platform_manager = getattr(self.context, "platform_manager", None)
            if platform_manager and hasattr(platform_manager, "get_insts"):
                adapters = platform_manager.get_insts()
            else:
                from astrbot.core.platform.platform_registry import get_platform_adapters
                adapters = get_platform_adapters()
            cqhttp = None
            for a in adapters:
                if a.__class__.__name__ == "AiocqhttpAdapter":
                    cqhttp = a
                    break
            if not cqhttp:
                self.logger.info("未检测到 Aiocqhttp 适配器，戳一戳统计不可用")
                return
            client = cqhttp.get_client()
            if not client:
                return

            # 若此时反向 WS 已就绪（如热重载场景），立即同步一次群列表与头衔备份
            await self._sync_onebot_groups_from_client(cqhttp, client)

            # 注册反向 WebSocket 连接建立回调：冷启动时 NapCat/Lagrange 连入后自动同步群列表并预备份原群头衔
            if hasattr(client, "on_websocket_connection") and callable(client.on_websocket_connection):
                @client.on_websocket_connection
                async def on_onebot_ws_connected(ws_event):
                    sid = getattr(ws_event, "self_id", None)
                    await self._sync_onebot_groups_from_client(cqhttp, client, self_id_hint=sid)
                    asyncio.create_task(
                        self._reconcile_qq_title_backups_and_restores(wait_seconds=1.0)
                    )

            @client.on_notice()
            async def on_poke(event):
                try:
                    if getattr(event, 'sub_type', None) != 'poke':
                        return
                    if str(getattr(event, 'target_id', '')) != str(getattr(event, 'self_id', '')):
                        return
                    gid = str(getattr(event, 'group_id', ''))
                    uid = str(getattr(event, 'user_id', ''))
                    if gid and uid:
                        self.logger.info(f"📌 戳一戳计入发言统计: {uid} in {gid}")
                        await self._record_message_stats(gid, uid, f"用户{uid}")
                except Exception as e:
                    self.logger.debug(f"戳一戳处理异常: {e}")

            self.logger.info("✅ 戳一戳统计与 OneBot 连接就绪监听注册成功")
            asyncio.create_task(self._reconcile_qq_title_backups_and_restores(wait_seconds=0.8))
        except Exception as e:
            self.logger.info(f"戳一戳监听注册失败（非 aiocqhttp 平台）: {e}")

    async def initialize(self):
        """初始化插件
        
        异步初始化插件的所有组件,包括数据管理器、配置和图片生成器.
        
        Raises:
            OSError: 当数据目录创建失败时抛出
            IOError: 当配置文件读写失败时抛出
            Exception: 其他初始化相关的异常
            
        Returns:
            None: 无返回值,初始化成功后设置initialized状态
            
        Example:
            >>> plugin = MessageStatsPlugin(context)
            >>> await plugin.initialize()
            >>> print(plugin.initialized)
            True
        """
        try:
            self.logger.info("群发言统计插件初始化中...")
            
            # 步骤1: 初始化数据管理器
            await self._initialize_data_manager()
            
            # 步骤2: 加载插件配置和创建图片生成器
            await self._load_plugin_config()
            
            # 步骤3: 设置数据管理器的配置引用
            self.data_manager.set_plugin_config(self.plugin_config)
            
            # 步骤4: 初始化定时任务管理器
            await self._initialize_timer_manager()
            
            # 步骤5: 设置缓存和最终初始化状态
            await self._setup_caches()
            
            # 启动后台批量保存任务（优化A）
            await self._start_background_save()

            # 后台协调 QQ 群原专属头衔预备份与开关关闭/黑名单后的自动恢复
            asyncio.create_task(self._reconcile_qq_title_backups_and_restores(wait_seconds=1.2))
            
            self.logger.info("群发言统计插件初始化完成")
            
        except (OSError, IOError) as e:
            self.logger.error(f"插件初始化失败: {e}")
            raise
    
    async def _initialize_data_manager(self):
        """初始化数据管理器
        
        负责初始化数据管理器的核心功能，包括目录创建和基础设置。
        
        Raises:
            OSError: 当数据目录创建失败时抛出
            IOError: 当文件操作失败时抛出
            
        Returns:
            None: 无返回值
        """
        await self.data_manager.initialize()
    
    async def _load_plugin_config(self):
        """更新插件配置和创建图片生成器
        
        从AstrBot配置更新插件配置，并创建和初始化图片生成器。
        
        Raises:
            ImportError: 当导入图片生成器相关模块失败时抛出
            
        Returns:
            None: 无返回值
        """
        # 更新插件配置（从AstrBot配置转换）
        self.plugin_config = self._attach_font_dirs(self._convert_to_plugin_config())
        
        # 同步更新缓存 set（支持纯群号与 UMO 选择器格式）并自动预加载 AstrBot 已存在的群聊
        self._milestone_set = set(self.plugin_config.milestone_targets)
        self._init_blocked_sets()
        self._preload_known_groups_from_astrbot_db()
        
        # 创建图片生成器
        self.image_generator = ImageGenerator(self.plugin_config, data_manager=self.data_manager)
        
        # 初始化图片生成器
        try:
            await self.image_generator.initialize()
            self.logger.info("图片生成器初始化成功")
        except ImageGenerationError as e:
            self.logger.warning(f"图片生成器初始化失败，已回退到文字模式: {e}")
            self.image_generator = None
            self.plugin_config.if_send_pic = 0
        
        # 记录当前配置状态
        self.logger.info(f"当前配置: 主题={self.plugin_config.theme}, 图片模式={self.plugin_config.if_send_pic}, 显示人数={self.plugin_config.rand}")
    
    async def _initialize_timer_manager(self):
        """初始化定时任务管理器
        
        创建并初始化定时任务管理器，尝试启动定时任务（不阻塞初始化过程）。
        
        Raises:
            ImportError: 当导入定时任务管理器模块失败时抛出
            OSError: 当系统操作失败时抛出
            IOError: 当文件操作失败时抛出
            RuntimeError: 当运行时错误发生时抛出
            AttributeError: 当属性访问错误时抛出
            ValueError: 当参数值错误时抛出
            TypeError: 当类型错误时抛出
            ConnectionError: 当连接错误时抛出
            asyncio.TimeoutError: 当异步操作超时时抛出
            
        Returns:
            None: 无返回值
        """
        try:
            from .utils.timer_manager import TimerManager
            self.timer_manager = TimerManager(self.data_manager, self.image_generator, self.context, self.group_unified_msg_origins)
            self.timer_manager.update_group_name_cache_batch(self._web_group_name_cache)
            self.logger.info("定时任务管理器初始化成功")
            # 注意：定时任务的启动在 _setup_caches 中统一进行，避免重复启动
                    
        except (ImportError, OSError, IOError) as e:
            self.logger.warning(f"定时任务管理器初始化失败: {e}")
            self.timer_manager = None
        except (RuntimeError, AttributeError, ValueError, TypeError, ConnectionError, asyncio.TimeoutError) as e:
            self.logger.warning(f"定时任务管理器初始化失败(运行时错误): {e}")
            self.timer_manager = None
    
    async def _setup_caches(self):
        """设置缓存和最终初始化状态
        
        完成插件初始化后的最终设置，包括缓存配置和状态标记。
        
        Raises:
            无特定异常抛出
            
        Returns:
            None: 无返回值
        """
        self.initialized = True
        
        # 插件初始化完成后，尝试启动定时任务
        if self.timer_manager and self.plugin_config.timer_enabled:
            try:
                self.logger.info("插件初始化完成，尝试启动定时任务...")
                # 确保unified_msg_origin映射表被正确传递
                if hasattr(self.timer_manager, 'push_service'):
                    self.timer_manager.push_service.group_unified_msg_origins = self.group_unified_msg_origins
                    self.logger.info(f"定时任务管理器已更新unified_msg_origin映射表: {list(self.group_unified_msg_origins.keys())}")
                else:
                    self.logger.warning("定时任务管理器未完全初始化，无法更新unified_msg_origin映射表")
                
                success = await self.timer_manager.update_config(self.plugin_config, self.group_unified_msg_origins)
                if success:
                    self.logger.info("定时任务启动成功")
                else:
                    self.logger.warning("定时任务启动失败，可能是因为群组unified_msg_origin尚未收集")
                    if self.plugin_config.timer_target_groups:
                        missing_groups = [g for g in self.plugin_config.timer_target_groups if g not in self.group_unified_msg_origins]
                        if missing_groups:
                            self.logger.info(f"缺少unified_msg_origin的群组: {missing_groups}")
            except (ImportError, AttributeError, RuntimeError) as e:
                self.logger.warning(f"定时任务启动失败: {e}")
                # 不影响插件的正常使用
            except (ValueError, TypeError, ConnectionError, asyncio.TimeoutError, KeyError) as e:
                # 修复：替换过于宽泛的Exception为具体异常类型
                self.logger.warning(f"定时任务启动失败(参数错误): {e}")
                # 不影响插件的正常使用
    
    # ========== 脏标记批量保存（优化A） ==========
    
    async def _start_background_save(self):
        """启动后台批量保存任务，每5分钟刷一次脏数据到磁盘"""
        if self._save_task and not self._save_task.done():
            return
        self._save_task = asyncio.create_task(self._background_save_loop())
        self.logger.debug("后台批量保存任务已启动")
    
    async def _stop_background_save(self):
        """停止后台保存任务并立即刷盘"""
        if self._save_task and not self._save_task.done():
            self._save_task.cancel()
            try:
                await self._save_task
            except (asyncio.CancelledError, Exception):
                pass
            self._save_task = None
        # 停止时强制刷所有脏数据
        await self._flush_dirty_data()
    
    async def _flush_dirty_data(self):
        """刷所有脏标记的数据到磁盘"""
        if self._umo_dirty:
            self._save_unified_msg_origins()
            self._umo_dirty = False
        if self._group_names_dirty:
            self._save_group_names()
            self._group_names_dirty = False
    
    async def _background_save_loop(self):
        """后台循环：每5分钟检查并写入脏数据"""
        try:
            while True:
                await asyncio.sleep(600)  # 10分钟（仅检查脏标记，无脏数据不写盘）
                await self._flush_dirty_data()
        except asyncio.CancelledError:
            await self._flush_dirty_data()
            raise
    
    async def terminate(self):
        """插件卸载清理"""
        try:
            self.logger.info("群发言统计插件卸载中...")
            
            # 停止后台保存并刷脏数据
            await self._stop_background_save()
            
            # 刷新数据管理器的脏数据
            await self.data_manager.flush_all()
            
            # 清理图片生成器
            if self.image_generator:
                await self.image_generator.cleanup()
            
            # 清理数据缓存
            await self.data_manager.clear_cache()
            
            # 清理成员缓存管理器
            self.member_cache.clear_all()
            self.logger.info("成员缓存已清理")
            
            self.initialized = False
            self.logger.info("群发言统计插件卸载完成")
            
        except (OSError, IOError) as e:
            self.logger.error(f"插件卸载失败: {e}")
    
    # ========== 消息监听 ==========
    
    @filter.event_message_type(EventMessageType.ALL)
    async def auto_message_listener(self, event: AstrMessageEvent):
        """自动消息监听器 - 监听所有消息并记录群成员发言统计"""
        # 日期在前的自然语言查询不能用 RegexFilter 注册，否则 AstrBot 后台会把
        # 完整正则表达式展示成命令名；在消息监听器中识别可保留自然语法并避免该问题。
        message_text = str(event.get_message_str() or "").strip()
        if CUSTOM_DATE_RANK_MESSAGE_PATTERN.fullmatch(message_text):
            try:
                custom_period = self._parse_custom_rank_period(message_text)
            except ValueError as exc:
                event.should_call_llm(False)
                yield event.plain_result(str(exc))
                async for result in self._yield_stop_command_event(event):
                    yield result
                return
            async for result in self._show_rank(event, custom_period=custom_period):
                yield result
            async for result in self._yield_stop_command_event(event):
                yield result
            return

        # 跳过命令消息
        if self._is_command_event(event):
            # 命令消息只交给 command handler 处理；同时关闭默认 LLM 回复，避免全量监听器让 is_wake=True
            try:
                event.should_call_llm(False)
            except Exception:
                pass
            return

        # 获取基本信息
        group_id = event.get_group_id()
        user_id = event.get_sender_id()
        
        # 跳过非群聊或无效用户
        if not group_id or not user_id:
            return
        
        # 转换为字符串并跳过机器人
        group_id, user_id = str(group_id), str(user_id)
        if self._is_bot_message(event, user_id):
            return
        
        # 检查群聊是否在屏蔽列表中（兼容纯群号与 UMO 格式）
        event_umo = getattr(event, "unified_msg_origin", "") or ""
        if self._is_blocked_group(group_id, event_umo):
            if self.plugin_config.detailed_logging_enabled:
                self.logger.debug(f"群聊 {group_id} 在屏蔽列表中，跳过统计")
            return

        # 根据该群独立解耦配置决定是否统计贴表情回应事件（如 OneBot/NapCat 的 group_msg_emoji_like）
        group_umo = event_umo or self.group_unified_msg_origins.get(group_id, "")
        group_cfg = (
            self.plugin_config.resolve_for_group(group_id, group_umo)
            if hasattr(self.plugin_config, "resolve_for_group")
            else self.plugin_config
        )
        if should_skip_emoji_reaction_event(
            event,
            count_emoji_reactions=bool(getattr(group_cfg, "count_emoji_reactions", False)),
        ):
            if self.plugin_config.detailed_logging_enabled:
                self.logger.debug(f"跳过贴表情回应事件统计: group={group_id}, user={user_id}")
            return

        # 收集群组的unified_msg_origin（重要：用于定时推送）
        await self._collect_group_unified_msg_origin(event)
        
        # 检测消息是否包含贴图/表情包/图片组件
        is_sticker = self._is_sticker_message(event)
        
        # 获取用户昵称并记录统计
        snapshot = extract_group_message_snapshot(event, user_id)
        nickname = snapshot.nickname
        avatar_url = snapshot.avatar_url
        fallback_avatar_url = None
        if is_official_platform(event):
            official_nick, official_avatar = cache_official_author_profile(event, group_id, user_id)
            nickname = official_nick or nickname
            avatar_url = official_avatar or avatar_url
            if not avatar_url:
                fallback_avatar_url = official_avatar_url(event, user_id)

        group_name = await self._cache_group_name(event, group_id, snapshot.group_name)
        cached_msg_text = None
        if getattr(self.plugin_config, "llm_cache_message_content", False):
            cached_msg_text = extract_clean_message_text(event)
        sticker_items = extract_sticker_items_from_event(event) if is_sticker else None
        await self._record_message_stats(
            group_id, user_id, nickname, group_name or snapshot.group_name, avatar_url,
            is_sticker=is_sticker, fallback_avatar_url=fallback_avatar_url,
            message_text=cached_msg_text,
            sticker_items=sticker_items,
        )

    # ========== 排行榜命令 ==========

    @filter.command("发言榜里程碑", alias={'发言里程碑'})
    async def show_my_milestone(self, event: AstrMessageEvent):
        """显示个人里程碑成就卡片，别名：发言里程碑"""
        # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
        event.should_call_llm(False)

        group_id = event.get_group_id()
        user_id = event.get_sender_id()

        if not group_id or not user_id:
            yield event.plain_result("无法获取群组或用户信息,请在群聊中使用此命令！")
            return
            
        group_id, user_id = str(group_id), str(user_id)
        
        try:
            # 获取群组数据
            group_data = await self.data_manager.get_group_data(group_id)
            if not group_data:
                yield event.plain_result("该群暂无发言数据！")
                return
            
            # 计算用户的群内排名、群总发言数与活跃群友数
            rank = 1
            group_total_messages = 0
            active_members = 0
            target_user_data = None

            for user_data_item in group_data:
                if not isinstance(user_data_item, UserData):
                    continue
                group_total_messages += user_data_item.message_count
                if user_data_item.message_count > 0:
                    active_members += 1
                if user_data_item.user_id == user_id:
                    target_user_data = user_data_item

            if not target_user_data:
                # 重新计算排名，如果用户没有发言数据
                for user_data_item in group_data:
                    if isinstance(user_data_item, UserData) and user_data_item.message_count > 0:
                        rank += 1
                current_count = 0
            else:
                current_count = target_user_data.message_count
                # 如果已经找到了 target_user_data，需要重新正确计算排名
                rank = 1
                for user_data_item in group_data:
                    if isinstance(user_data_item, UserData) and user_data_item.message_count > current_count:
                        rank += 1

            # 计算击败的活跃群友百分比（基于群内排名）
            percentage = self._calc_beat_percentage(rank, active_members)
            
            # 计算今日发言数
            daily_count = 0
            if target_user_data:
                from datetime import date as date_cls
                today = date_cls.today()
                daily_count = target_user_data.get_message_count_in_period(today, today)
            
            # 计算活跃天数
            active_days = 0
            if target_user_data:
                target_user_data._ensure_message_dates()
                active_days = len(target_user_data._message_dates)
            
            # 获取最后发言日期
            last_date = ""
            if target_user_data and target_user_data.last_date:
                last_date = target_user_data.last_date

            nickname = await self._get_user_display_name(
                event,
                group_id,
                user_id,
                local_nickname=target_user_data.nickname if target_user_data else None,
            )
            
            # 创建群组信息
            unified_msg_origin = self.group_unified_msg_origins.get(str(group_id), "")
            group_info = GroupInfo(group_id=str(group_id), unified_msg_origin=unified_msg_origin)
            group_name = await self._get_group_name(event, group_id)
            group_info.group_name = group_name

            if not self.image_generator:
                yield event.plain_result("图片生成器未初始化，无法生成个人里程碑卡片！")
                return

            # 计算表情包数量和占比
            sticker_count = 0
            if target_user_data:
                sticker_count = target_user_data.sticker_count
            sticker_percentage = round(sticker_count / current_count * 100, 1) if current_count > 0 else 0

            # 生成里程碑个人成就卡片（复用记录时存下的头像，兼容 QQ 官方 Bot openid）
            milestone_avatar_url = target_user_data.avatar_url if target_user_data else ""
            image_path = await self.image_generator.generate_milestone_image(
                user_id=user_id,
                nickname=nickname,
                milestone_count=current_count,
                rank=rank,
                daily_count=daily_count,
                active_days=active_days,
                last_date=last_date,
                group_total_messages=group_total_messages,
                percentage=percentage,
                group_info=group_info,
                sticker_count=sticker_count,
                sticker_percentage=sticker_percentage,
                avatar_url=milestone_avatar_url or ""
            )
            
            if not image_path:
                yield event.plain_result("个人里程碑卡片生成失败！")
                return
            
            # 使用框架标准的 image_result 返回图片
            yield event.image_result(image_path)
            self._schedule_file_cleanup(image_path)

        except Exception as e:
            self.logger.error(f"里程碑获取失败: {e}", exc_info=True)
            yield event.plain_result("获取里程碑失败，请稍后重试！")

    
    @filter.command("发言榜帮助", alias={'发言帮助', '发言榜菜单', '水群榜帮助', '发言统计帮助'})
    async def show_help_menu(self, event: AstrMessageEvent):
        """显示帮助菜单，别名：发言帮助/发言榜菜单/水群榜帮助/发言统计帮助"""
        # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
        event.should_call_llm(False)

        async for result in self._show_help(event):
            yield result
        async for result in self._yield_stop_command_event(event):
            yield result

    @filter.command("发言榜", alias={'水群榜', 'B话榜', '发言排行', '发言统计'})
    async def show_full_rank(self, event: AstrMessageEvent, date_expr: str = ""):
        """显示总排行榜，支持可选的指定日期或日期区间。"""
        if date_expr.strip() in ('帮助', '菜单', 'help'):
            # 兼容「发言榜 帮助」这种带空格的写法
            async for result in self._show_help(event):
                yield result
            async for result in self._yield_stop_command_event(event):
                yield result
            return
        if date_expr:
            try:
                custom_period = self._parse_custom_rank_period(date_expr)
            except ValueError as exc:
                yield event.plain_result(str(exc))
                async for result in self._yield_stop_command_event(event):
                    yield result
                return
            async for result in self._show_rank(event, custom_period=custom_period):
                yield result
        else:
            async for result in self._show_rank(event, RankType.TOTAL):
                yield result
        async for result in self._yield_stop_command_event(event):
            yield result

    @filter.command("今日发言榜", alias={'今日水群榜', '今日发言排行', '今日B话榜'})
    async def show_daily_rank(self, event: AstrMessageEvent):
        """显示今日排行榜，别名：今日水群榜/今日发言排行/今日B话榜"""
        async for result in self._show_rank(event, RankType.DAILY):
            yield result
        async for result in self._yield_stop_command_event(event):
            yield result
    
    @filter.command("本周发言榜", alias={'本周水群榜', '本周发言排行', '本周B话榜'})
    async def show_weekly_rank(self, event: AstrMessageEvent):
        """显示本周排行榜，别名：本周水群榜/本周发言排行/本周B话榜"""
        async for result in self._show_rank(event, RankType.WEEKLY):
            yield result
        async for result in self._yield_stop_command_event(event):
            yield result
    
    @filter.command("本月发言榜", alias={'本月水群榜', '本月发言排行', '本月B话榜'})
    async def show_monthly_rank(self, event: AstrMessageEvent):
        """显示本月排行榜，别名：本月水群榜/本月发言排行/本月B话榜"""
        async for result in self._show_rank(event, RankType.MONTHLY):
            yield result
        async for result in self._yield_stop_command_event(event):
            yield result
    
    @filter.command("本年发言榜", alias={'本年水群榜', '本年发言排行', '本年B话榜', '年榜'})
    async def show_yearly_rank(self, event: AstrMessageEvent):
        """显示本年排行榜，别名：本年水群榜/本年发言排行/本年B话榜/年榜"""
        async for result in self._show_rank(event, RankType.YEARLY):
            yield result
        async for result in self._yield_stop_command_event(event):
            yield result
    
    @filter.command("去年发言榜", alias={'去年水群榜', '去年发言排行', '去年B话榜'})
    async def show_last_year_rank(self, event: AstrMessageEvent):
        """显示去年排行榜，别名：去年水群榜/去年发言排行/去年B话榜"""
        async for result in self._show_rank(event, RankType.LAST_YEAR):
            yield result
        async for result in self._yield_stop_command_event(event):
            yield result

    @filter.command("昨日发言榜", alias={'昨天发言榜', '昨日排行', '昨日水群榜', '昨日B话榜'})
    async def show_yesterday_rank(self, event: AstrMessageEvent):
        """显示昨日排行榜，别名：昨天发言榜/昨日排行/昨日水群榜/昨日B话榜"""
        async for result in self._show_rank(event, RankType.YESTERDAY):
            yield result
        async for result in self._yield_stop_command_event(event):
            yield result

    async def _render_personal_stats_card(self, data: dict, render_mode: str) -> Optional[str]:
        html_content = await self.image_generator.build_personal_stats_html(data)
        if not html_content:
            return None

        render = self.image_generator.generate_personal_stats_image
        width = self.image_generator.PERSONAL_STATS_WIDTH
        if render_mode == 't2i':
            return await self._render_html_via_t2i(html_content, width) or await render(html_content)
        return await render(html_content) or await self._render_html_via_t2i(html_content, width)

    @filter.command("查看发言", alias={'查询发言', '我的发言'})
    async def show_personal_stats(self, event: AstrMessageEvent, target_user: str = ""):
        """显示个人发言统计，支持查询他人(带@或填ID)"""
        # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
        event.should_call_llm(False)

        group_id = event.get_group_id()
        if not group_id:
            yield event.plain_result("无法获取群组信息,请在群聊中使用此命令！")
            async for result in self._yield_stop_command_event(event):
                yield result
            return

        group_id = str(group_id)
        target_uid = str(event.get_sender_id())
        
        # 解析目标用户
        if target_user:
            # 尝试从消息组件提取 AT
            from astrbot.core.message.components import At
            if hasattr(event, 'message_obj') and event.message_obj:
                for comp in event.message_obj.message:
                    if isinstance(comp, At) and hasattr(comp, 'qq'):
                        target_uid = str(comp.qq)
                        break
                else:
                    # 正则备用提取
                    m = re.search(r'qq="?(\d+)"?', event.message_str or "")
                    if m:
                        target_uid = str(m.group(1))
                    else:
                        target_str = target_user.strip().replace('@', '')
                        if target_str.isdigit():
                            target_uid = target_str
        
        try:
            group_data = await self.data_manager.get_group_data(group_id)
            if not group_data:
                yield event.plain_result("该群暂无发言数据！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return
            
            target_user_data = None
            total_messages_all = 0
            rank = 1
            
            # 聚合数据
            for u in group_data:
                if not isinstance(u, UserData):
                    continue
                total_messages_all += u.message_count
                if u.user_id == target_uid:
                    target_user_data = u
            
            if not target_user_data:
                yield event.plain_result(f"未找到该用户的发言记录！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return
                
            # 计算排名
            for u in group_data:
                if isinstance(u, UserData) and u.message_count > target_user_data.message_count:
                    rank += 1
            
            from datetime import date as date_cls, timedelta
            today = date_cls.today()
            week_start = today - timedelta(days=today.weekday())
            month_start = today.replace(day=1)
            
            daily_count = target_user_data.get_message_count_in_period(today, today)
            yesterday = today - timedelta(days=1)
            yesterday_count = target_user_data.get_message_count_in_period(yesterday, yesterday)
            weekly_count = target_user_data.get_message_count_in_period(week_start, today)
            monthly_count = target_user_data.get_message_count_in_period(month_start, today)
            
            target_user_data._ensure_message_dates()
            active_days = len(target_user_data._message_dates)
            percentage = (target_user_data.message_count / total_messages_all * 100) if total_messages_all > 0 else 0
            
            nickname = await self._get_user_display_name(
                event,
                group_id,
                target_uid,
                local_nickname=target_user_data.nickname,
            )
            render_mode = self.plugin_config.render_mode
            render_image = render_mode != 'text' and self.image_generator is not None

            avatar_url = ""
            if render_image:
                group_name = await self._get_group_name(event, group_id)
                group_info = GroupInfo(group_id=group_id, group_name=group_name)
                if is_official_platform(event):
                    author_id, _, author_avatar = official_author_profile(event)
                    if author_id == target_uid:
                        avatar_url = author_avatar
                if not avatar_url:
                    await self.image_generator._prefetch_avatars([target_user_data], group_info)
                    avatar_url = self.image_generator._get_avatar_url(target_user_data, nickname, group_info)
                
            is_title_blocked = (
                self.plugin_config.is_user_title_blocked(target_uid, group_id)
                if hasattr(self.plugin_config, "is_user_title_blocked")
                else False
            )
            data = {
                'group_id': group_id,
                'unified_msg_origin': getattr(event, "unified_msg_origin", "") or self.group_unified_msg_origins.get(group_id, ""),
                'nickname': nickname,
                'user_id': target_uid,
                'avatar_url': avatar_url,
                'total': target_user_data.message_count,
                'daily': daily_count,
                'yesterday': yesterday_count,
                'weekly': weekly_count,
                'monthly': monthly_count,
                'active_days': active_days,
                'last_date': target_user_data.last_date,
                'llm_title': None if is_title_blocked else (target_user_data.llm_title or target_user_data.display_title),
                'llm_color': None if is_title_blocked else (target_user_data.llm_title_color or target_user_data.display_title_color),
                'rank': rank,
                'percentage': f"{percentage:.1f}",
            }
            
            if render_image:
                img_path = await self._render_personal_stats_card(data, render_mode)
                if img_path:
                    image_result = event.image_result(img_path)
                    try:
                        # QQ 官方机器人的图片结果如果继续走 AstrBot 的统一
                        # 引用/@ 装饰流程，At 会被序列化为 <qqbot-at-user ... />
                        # 并在部分官机群聊中作为纯文本显示。直接发送可避免
                        # 框架再向图片消息附加 Reply/At 组件。
                        if is_official_platform(event):
                            await event.send(image_result)
                        else:
                            yield image_result
                    finally:
                        if os.path.isfile(img_path):
                            self._schedule_file_cleanup(img_path)
                    async for result in self._yield_stop_command_event(event):
                        yield result
                    return
            
            text = f"【个人发言统计】\n用户: {nickname} ({target_uid})\n"
            text += f"总发言: {target_user_data.message_count}次 (第{rank}名, 占比{percentage:.1f}%)\n"
            text += f"今日: {daily_count}次 | 本周: {weekly_count}次 | 本月: {monthly_count}次\n"
            text += f"活跃天数: {active_days}天 | 最近互动: {target_user_data.last_date or '未知'}"
            if data['llm_title']:
                text += f"\n当前头衔: {data['llm_title']}"
            text_result = event.plain_result(text)
            if is_official_platform(event):
                # 与图片结果保持一致，避免官机的自动 @ 标签被当成文本。
                await event.send(text_result)
            else:
                yield text_result
            async for result in self._yield_stop_command_event(event):
                yield result
            
        except Exception as e:
            self.logger.error(f"查看发言失败: {e}", exc_info=True)
            yield event.plain_result("查询发言记录失败,请稍后重试！")
            async for result in self._yield_stop_command_event(event):
                yield result
    
    # ========== 设置命令 ==========
    
    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜数量")
    async def set_rank_count(self, event: AstrMessageEvent):
        """设置排行榜显示人数（默认针对当前群独立设置，支持 跟随全局 或 全局 <人数>）"""
        try:
            event.should_call_llm(False)
            group_id = event.get_group_id()
            if not group_id:
                yield event.plain_result("无法获取群组信息,请在群聊中使用此命令！")
                return

            group_id = str(group_id)
            umo = getattr(event, "unified_msg_origin", "") or self.group_unified_msg_origins.get(group_id, "")
            args = event.message_str.split()[1:] if hasattr(event, 'message_str') else []
            prefix = (self._get_wake_prefixes() or ["/"])[0]

            if not args:
                eff_cfg = self.plugin_config.resolve_for_group(group_id, umo)
                src = self.plugin_config.get_group_override_sources(group_id, umo).get("rand", "跟随全局默认")
                yield event.plain_result(
                    f"📊 本群当前排行榜显示人数：{eff_cfg.rand} 人（{src}，全局默认 {self.plugin_config.rand} 人）\n"
                    f"用法：\n"
                    f"• 仅设置本群：{prefix}设置发言榜数量 15\n"
                    f"• 恢复跟随全局：{prefix}设置发言榜数量 跟随全局\n"
                    f"• 修改全局默认：{prefix}设置发言榜数量 全局 20"
                )
                return

            raw_first = args[0].strip()
            reset_aliases = {"跟随全局", "重置", "清除", "取消", "reset", "follow_global", "0"}
            if raw_first.lower() in reset_aliases or raw_first in reset_aliases:
                self.plugin_config.upsert_group_rule(group_id, unified_msg_origin=umo, rand=0)
                await self._persist_group_rules_config()
                yield event.plain_result(
                    f"✅ 已恢复本群排行榜显示人数为跟随全局默认（当前 {self.plugin_config.rand} 人）！"
                )
                return

            is_global_target = raw_first in {"全局", "所有群", "global"} and len(args) >= 2
            num_token = args[1].strip() if is_global_target else raw_first

            try:
                count = int(num_token)
                if count < self.RANK_COUNT_MIN or count > self.MAX_RANK_COUNT:
                    yield event.plain_result(f"数量必须在{self.RANK_COUNT_MIN}-{self.MAX_RANK_COUNT}之间！")
                    return
            except ValueError:
                yield event.plain_result("数量必须是数字（或填 跟随全局）！")
                return

            if is_global_target:
                self.plugin_config.rand = count
                await self._persist_group_rules_config(extra_top_keys={"rand": count})
                yield event.plain_result(f"✅ 全局默认排行榜显示人数已设置为 {count} 人！")
            else:
                self.plugin_config.upsert_group_rule(group_id, unified_msg_origin=umo, rand=count)
                await self._persist_group_rules_config()
                yield event.plain_result(f"✅ 本群排行榜显示人数已单独设置为 {count} 人！")

        except Exception as e:
            self.logger.error(f"设置排行榜数量失败: {e}", exc_info=True)
            yield event.plain_result("设置失败,请稍后重试")

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜图片")
    async def set_image_mode(self, event: AstrMessageEvent):
        """设置排行榜的显示模式（图片或文字）
        
        根据用户输入的参数设置排行榜的显示模式：
        - 1/true/开/on/yes: 设置为图片模式
        - 0/false/关/off/no: 设置为文字模式
        
        返回相应的设置成功提示信息。
        """
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            # 获取群组ID
            group_id = event.get_group_id()
            if not group_id:
                yield event.plain_result("无法获取群组信息,请在群聊中使用此命令！")
                return
            
            group_id = str(group_id)
            
            # 获取参数
            args = event.message_str.split()[1:] if hasattr(event, 'message_str') else []
            
            if not args:
                yield event.plain_result("请指定模式！用法:#设置发言榜图片 1")
                return
            
            # 验证模式
            mode = args[0].lower()
            if mode in self.IMAGE_MODE_ENABLE_ALIASES:
                send_pic = 1
                mode_text = "图片模式"
            elif mode in self.IMAGE_MODE_DISABLE_ALIASES:
                send_pic = 0
                mode_text = "文字模式"
            else:
                yield event.plain_result("模式参数错误！可用:1/true/开 或 0/false/关")
                return
            
            # 保存配置
            config = await self.data_manager.get_config()
            config.if_send_pic = send_pic
            await self.data_manager.save_config(config)
            
            yield event.plain_result(f"排行榜显示模式已设置为 {mode_text}！")
            
        except Exception as e:
            self.logger.error(f"设置图片模式失败: {e}", exc_info=True)
            yield event.plain_result("设置失败,请稍后重试")

    _THEME_LABELS = {
        "default": "默认模板（经典浅色）",
        "cartoon_light": "手绘卡通（浅色）",
        "cartoon_dark": "手绘卡通（深色）",
        "liquid_glass": "液态玻璃（浅色）",
        "liquid_glass_dark": "液态玻璃（深色）",
        "snow": "晴雪（浅色）",
        "snow_dark": "雪夜（深色）",
        "scrapbook": "手记（浅色）",
        "scrapbook_dark": "手记（深色）",
        "geek": "极客（深色）",
        "geek_light": "极客（浅色）",
    }

    _THEME_INPUT_ALIASES = {
        "default": "default",
        "默认": "default",
        "默认模板": "default",
        "经典": "default",
        "经典默认": "default",
        "cartoon": "cartoon_light",
        "cartoon_light": "cartoon_light",
        "卡通": "cartoon_light",
        "手绘卡通": "cartoon_light",
        "卡通浅色": "cartoon_light",
        "cartoon_dark": "cartoon_dark",
        "卡通深色": "cartoon_dark",
        "手绘卡通深色": "cartoon_dark",
        "liquid_glass": "liquid_glass",
        "glass": "liquid_glass",
        "液态玻璃": "liquid_glass",
        "玻璃": "liquid_glass",
        "liquid_glass_dark": "liquid_glass_dark",
        "glass_dark": "liquid_glass_dark",
        "液态玻璃深色": "liquid_glass_dark",
        "玻璃深色": "liquid_glass_dark",
        "snow": "snow",
        "晴雪": "snow",
        "下雪": "snow",
        "snow_dark": "snow_dark",
        "雪夜": "snow_dark",
        "下雪深色": "snow_dark",
        "scrapbook": "scrapbook",
        "手记": "scrapbook",
        "活泼": "scrapbook",
        "手账": "scrapbook",
        "贴纸": "scrapbook",
        "活泼手记": "scrapbook",
        "活泼手记贴纸": "scrapbook",
        "scrapbook_dark": "scrapbook_dark",
        "手记深色": "scrapbook_dark",
        "活泼深色": "scrapbook_dark",
        "手账深色": "scrapbook_dark",
        "贴纸深色": "scrapbook_dark",
        "geek": "geek",
        "极客": "geek",
        "极客精密": "geek",
        "极客深色": "geek",
        "geek_light": "geek_light",
        "极客浅色": "geek_light",
        "极客白": "geek_light",
    }

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜主题", alias={"设置排行榜主题", "切换发言榜主题"})
    async def set_rank_theme_cmd(self, event: AstrMessageEvent, theme_arg: str = ""):
        """快捷切换排行榜与个人统计卡主题风格（默认对当前群独立生效，支持 跟随全局 或 全局 <主题>）"""
        try:
            event.should_call_llm(False)
            raw_arg = str(theme_arg or "").strip()
            if hasattr(event, "message_str") and event.message_str:
                parts = event.message_str.split(maxsplit=1)
                if len(parts) > 1:
                    raw_arg = parts[1].strip()

            group_id = str(event.get_group_id() or "").strip()
            umo = (
                getattr(event, "unified_msg_origin", "")
                or (self.group_unified_msg_origins.get(group_id, "") if group_id else "")
            )
            eff_cfg = (
                self.plugin_config.resolve_for_group(group_id, umo)
                if group_id
                else self.plugin_config
            )
            curr_theme = str(getattr(eff_cfg, "theme", "default") or "default")
            curr_label = self._THEME_LABELS.get(curr_theme, curr_theme)
            global_theme = str(getattr(self.plugin_config, "theme", "default") or "default")
            global_label = self._THEME_LABELS.get(global_theme, global_theme)
            src = (
                self.plugin_config.get_group_override_sources(group_id, umo).get("theme", "跟随全局默认")
                if group_id
                else "全局默认"
            )
            prefix = (self._get_wake_prefixes() or ["/"])[0]

            if not raw_arg:
                yield event.plain_result(
                    f"🎨 本群当前排行榜主题：{curr_label}（{src}）\n"
                    f"• 全局默认主题：{global_label}\n"
                    f"━━━━━━━━━━━━━━\n"
                    f"可选主题：\n"
                    f"• 默认模板（default）\n"
                    f"• 手记（scrapbook）/ 手记深色（scrapbook_dark）\n"
                    f"• 极客（geek）/ 极客浅色（geek_light）\n"
                    f"• 晴雪（snow）/ 雪夜（snow_dark）\n"
                    f"• 液态玻璃（liquid_glass）/ 液态玻璃深色（liquid_glass_dark）\n"
                    f"• 卡通（cartoon_light）/ 卡通深色（cartoon_dark）\n"
                    f"━━━━━━━━━━━━━━\n"
                    f"用法示例：\n"
                    f"• 单独设置本群：{prefix}设置发言榜主题 手记\n"
                    f"• 恢复跟随全局：{prefix}设置发言榜主题 跟随全局\n"
                    f"• 修改全局默认：{prefix}设置发言榜主题 全局 极客"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            tokens = raw_arg.split()
            reset_aliases = {"跟随全局", "重置", "清除", "取消", "reset", "follow_global"}
            if group_id and (raw_arg.lower() in reset_aliases or raw_arg in reset_aliases):
                self.plugin_config.upsert_group_rule(
                    group_id, unified_msg_origin=umo, theme="follow_global"
                )
                await self._persist_group_rules_config()
                yield event.plain_result(
                    f"✅ 已恢复本群主题为跟随全局默认：{global_label}（{global_theme}）"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            is_global_target = (not group_id) or (
                len(tokens) >= 2 and tokens[0] in {"全局", "所有群", "global"}
            )
            theme_token = " ".join(tokens[1:]).strip() if (len(tokens) >= 2 and tokens[0] in {"全局", "所有群", "global"}) else raw_arg

            target_theme = self._THEME_INPUT_ALIASES.get(theme_token.lower()) or self._THEME_INPUT_ALIASES.get(theme_token)
            if not target_theme:
                yield event.plain_result(
                    "❌ 未识别该主题！\n"
                    "可用名称：默认模板（default）、手记（scrapbook）、手记深色（scrapbook_dark）、极客（geek）、极客浅色（geek_light）、"
                    "晴雪（snow）、雪夜（snow_dark）、液态玻璃（liquid_glass）、卡通（cartoon_light）\n"
                    "（或填 跟随全局 / 全局 <主题名>）"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            label = self._THEME_LABELS.get(target_theme, target_theme)
            if is_global_target:
                self.plugin_config.theme = target_theme
                await self._persist_group_rules_config(extra_top_keys={"theme": target_theme})
                yield event.plain_result(
                    f"✅ 全局默认排行榜与个人统计卡主题已切换为：{label}（{target_theme}）"
                )
            else:
                self.plugin_config.upsert_group_rule(
                    group_id, unified_msg_origin=umo, theme=target_theme
                )
                await self._persist_group_rules_config()
                yield event.plain_result(
                    f"✅ 本群专属排行榜与个人统计卡主题已切换为：{label}（{target_theme}）"
                )
            async for result in self._yield_stop_command_event(event):
                yield result

        except Exception as e:
            self.logger.error(f"设置排行榜主题失败: {e}", exc_info=True)
            yield event.plain_result("设置失败,请稍后重试")
            async for result in self._yield_stop_command_event(event):
                yield result

    async def _persist_group_rules_config(self, extra_top_keys: Optional[dict] = None):
        """将更新后的统一群组规则列表 timer_tasks（及可选全局键）同步写入插件配置与 AstrBot Web 面板配置。"""
        config = self.plugin_config
        if self.image_generator is not None:
            self.image_generator.config = config
            self.image_generator._update_template_path()
        self.data_manager.set_plugin_config(config)
        await self.data_manager.save_config(config)
        if self.config is not None:
            try:
                serialized_tasks = [task.to_dict() for task in config.timer_tasks]
                if hasattr(self.config, "__setitem__"):
                    self.config["timer_tasks"] = serialized_tasks
                    if "llm_group_title_styles" in self.config:
                        self.config["llm_group_title_styles"] = [
                            rule.to_dict() for rule in config.llm_group_title_styles
                        ]
                    if extra_top_keys:
                        for k, v in extra_top_keys.items():
                            self.config[k] = v
                if hasattr(self.config, "save_config"):
                    result = self.config.save_config()
                    if hasattr(result, "__await__"):
                        await result
            except Exception as e:
                self.logger.warning(f"同步保存 AstrBot 群组规则配置失败: {e}")

    async def _persist_group_title_styles_config(self):
        """向后兼容别名：同步保存统一群组规则配置。"""
        await self._persist_group_rules_config()

    def _build_group_title_style_status_text(self, group_id: str, unified_msg_origin: str = "") -> str:
        """生成当前群组所有独立解耦配置（主题、人数、趋势、贴表情、头衔风格、刷新周期）的状态汇总文本。"""
        from .utils.llm_analyzer import (
            REFRESH_PERIOD_LABELS,
            TITLE_STYLE_LABELS,
            normalize_refresh_period,
            normalize_title_style,
        )

        root_cfg = self.plugin_config
        eff_cfg = root_cfg.resolve_for_group(group_id, unified_msg_origin)
        sources = root_cfg.get_group_override_sources(group_id, unified_msg_origin)

        theme_key = str(getattr(eff_cfg, "theme", "default") or "default")
        theme_label = self._THEME_LABELS.get(theme_key, theme_key)

        eff_style_key = normalize_title_style(eff_cfg.llm_title_style)
        eff_style_label = TITLE_STYLE_LABELS.get(eff_style_key, eff_style_key)

        period_key = normalize_refresh_period(getattr(eff_cfg, "llm_refresh_period", "daily"))
        period_label = REFRESH_PERIOD_LABELS.get(period_key, period_key)

        trend_text = (
            f"开启（总榜近 {eff_cfg.rank_trend_days} 天）"
            if eff_cfg.rank_trend_enabled
            else "已关闭"
        )
        trend_src = (
            sources["rank_trend_enabled"]
            if sources["rank_trend_enabled"] != "跟随全局默认"
            else sources["rank_trend_days"]
        )
        reaction_text = "计入发言次数" if eff_cfg.count_emoji_reactions else "不计入"

        cache_on = bool(getattr(eff_cfg, "llm_cache_message_content", False))
        max_cached = getattr(eff_cfg, "llm_max_cached_messages", 30)
        cache_text = f"已开启（最多 {max_cached} 条/人）" if cache_on else "未开启（仅按统计数据生成）"
        full_blocked_set = {
            str(u).strip()
            for u in (getattr(root_cfg, "blocked_users", []) or [])
            if str(u).strip()
        }
        blocked_cnt = len(
            root_cfg.get_title_blocked_user_ids_for_group(group_id) - full_blocked_set
        )
        blocked_text = f"{blocked_cnt} 人已屏蔽头衔" if blocked_cnt > 0 else "暂无"

        title_top_n = max(0, int(getattr(eff_cfg, "llm_title_top_n", 0) or 0))
        top_n_text = f"仅前 {title_top_n} 名" if title_top_n > 0 else f"全部上榜成员（前 {eff_cfg.rand} 名）"
        sync_interval = getattr(root_cfg, "llm_sync_qq_title_interval", 3)

        prefix = (self._get_wake_prefixes() or ["/"])[0]
        return (
            f"⚙️ 本群发言榜独立配置状态\n"
            f"━━━━━━━━━━━━━━\n"
            f"• 排行榜主题：{theme_label}（{sources['theme']}）\n"
            f"• 显示人数：{eff_cfg.rand} 人（{sources['rand']}）\n"
            f"• 趋势显示：{trend_text}（{trend_src}）\n"
            f"• 贴表情统计：{reaction_text}（{sources['count_emoji_reactions']}）\n"
            f"• 头衔风格：{eff_style_label}（{sources['title_style']}）\n"
            f"• 头衔刷新周期：{period_label}（{sources['llm_refresh_period']}）\n"
            f"• 头衔刷新名额：{top_n_text}（{sources['llm_title_top_n']}）\n"
            f"• QQ头衔下发间隔：{sync_interval} 秒（带随机抖动与风控熔断）\n"
            f"• 消息内容分析：{cache_text}\n"
            f"• 头衔黑名单：{blocked_text}（可发 {prefix}不想玩头衔 自助退出）\n"
            f"━━━━━━━━━━━━━━\n"
            f"💡 本群独立设置指令（参数填「跟随全局」即可恢复默认）：\n"
            f"• {prefix}设置发言榜主题 手记/极客/晴雪/...\n"
            f"• {prefix}设置发言榜数量 15\n"
            f"• {prefix}设置发言榜趋势 开/关/天数(2-30)\n"
            f"• {prefix}设置发言榜贴表情 开/关\n"
            f"• {prefix}设置发言榜头衔风格 抽象/文艺/修仙/...\n"
            f"• {prefix}设置发言榜头衔周期 天/星期/月/增量\n"
            f"• {prefix}设置发言榜头衔名额 10（或 0/跟随全局）"
        )

    @filter.command("发言榜头衔风格", alias={"查看头衔风格", "当前头衔风格", "本群发言榜设置", "发言榜本群设置"})
    async def show_group_title_style(self, event: AstrMessageEvent):
        """查看本群当前生效的所有独立设置与头衔风格"""
        event.should_call_llm(False)
        group_id = event.get_group_id()
        if not group_id:
            yield event.plain_result("无法获取群组信息,请在群聊中使用此命令！")
            async for result in self._yield_stop_command_event(event):
                yield result
            return

        umo = getattr(event, "unified_msg_origin", "") or self.group_unified_msg_origins.get(str(group_id), "")
        yield event.plain_result(self._build_group_title_style_status_text(str(group_id), umo))
        async for result in self._yield_stop_command_event(event):
            yield result

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜头衔风格", alias={"设置头衔风格"})
    async def set_group_title_style_cmd(self, event: AstrMessageEvent, style_arg: str = ""):
        """为当前群组单独设置或重置头衔生成风格"""
        try:
            event.should_call_llm(False)
            group_id = event.get_group_id()
            if not group_id:
                yield event.plain_result("无法获取群组信息,请在群聊中使用此命令！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            group_id_str = str(group_id)
            umo = getattr(event, "unified_msg_origin", "") or self.group_unified_msg_origins.get(group_id_str, "")
            raw_arg = str(style_arg or "").strip()
            if not raw_arg and hasattr(event, "message_str") and event.message_str:
                parts = event.message_str.split(maxsplit=1)
                if len(parts) > 1:
                    raw_arg = parts[1].strip()

            if not raw_arg:
                yield event.plain_result(self._build_group_title_style_status_text(group_id_str, umo))
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            from .utils.llm_analyzer import (
                TITLE_STYLE_LABELS,
                normalize_title_style,
                parse_title_style_input,
            )

            reset_aliases = {"跟随全局", "全局", "重置", "清除", "取消", "reset", "global", "clear"}
            if raw_arg.lower() in reset_aliases or raw_arg in reset_aliases:
                self.plugin_config.set_group_title_style(group_id_str, None, umo)
                await self._persist_group_title_styles_config()
                global_key = normalize_title_style(self.plugin_config.llm_title_style)
                global_label = TITLE_STYLE_LABELS.get(global_key, global_key)
                yield event.plain_result(
                    f"✅ 已清除本群独立头衔风格设置，当前恢复跟随全局默认：{global_label}"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            parsed_style = parse_title_style_input(raw_arg)
            if parsed_style is None or parsed_style == "custom":
                yield event.plain_result(
                    "❌ 未识别该头衔风格！\n"
                    "可用预设：默认（趣味综合）、抽象、文艺、修仙、中二、赛博、打工人\n"
                    "恢复全局：跟随全局（或 重置）\n"
                    "（如需为本群单独编写自定义提示词，请在 AstrBot Web 插件配置页的「按群单独设置头衔风格」中配置）"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            self.plugin_config.set_group_title_style(group_id_str, parsed_style, umo)
            await self._persist_group_title_styles_config()
            label = TITLE_STYLE_LABELS.get(parsed_style, parsed_style)
            yield event.plain_result(
                f"✅ 本群专属头衔风格已设置为：{label}\n"
                f"下次为本群生成头衔时将自动按新风格刷新！"
            )
            async for result in self._yield_stop_command_event(event):
                yield result

        except Exception as e:
            self.logger.error(f"设置本群头衔风格失败: {e}", exc_info=True)
            yield event.plain_result("设置失败,请稍后重试")
            async for result in self._yield_stop_command_event(event):
                yield result

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜头衔周期", alias={"设置头衔刷新周期", "设置头衔周期"})
    async def set_llm_refresh_period_cmd(self, event: AstrMessageEvent, period_arg: str = ""):
        """设置 LLM 头衔自动刷新周期（默认针对当前群独立生效，支持 跟随全局 或 全局 <周期>）"""
        try:
            event.should_call_llm(False)
            raw_arg = str(period_arg or "").strip()
            if hasattr(event, "message_str") and event.message_str:
                parts = event.message_str.split(maxsplit=1)
                if len(parts) > 1:
                    raw_arg = parts[1].strip()

            from .utils.llm_analyzer import (
                REFRESH_PERIOD_LABELS,
                normalize_refresh_period,
                parse_refresh_period_input,
            )

            group_id = str(event.get_group_id() or "").strip()
            umo = (
                getattr(event, "unified_msg_origin", "")
                or (self.group_unified_msg_origins.get(group_id, "") if group_id else "")
            )
            eff_cfg = (
                self.plugin_config.resolve_for_group(group_id, umo)
                if group_id
                else self.plugin_config
            )
            prefix = (self._get_wake_prefixes() or ["/"])[0]

            if not raw_arg:
                curr = normalize_refresh_period(getattr(eff_cfg, "llm_refresh_period", "daily"))
                curr_label = REFRESH_PERIOD_LABELS.get(curr, curr)
                src = (
                    self.plugin_config.get_group_override_sources(group_id, umo).get(
                        "llm_refresh_period", "跟随全局默认"
                    )
                    if group_id
                    else "全局默认"
                )
                yield event.plain_result(
                    f"🔄 本群当前头衔自动刷新周期：{curr_label}（{src}）\n"
                    f"可用选项：天（每日）/ 星期（每周）/ 月（每月）/ 增量（仅按发言增量）\n"
                    f"用法示例：\n"
                    f"• 单独设置本群：{prefix}设置发言榜头衔周期 星期\n"
                    f"• 恢复跟随全局：{prefix}设置发言榜头衔周期 跟随全局\n"
                    f"• 修改全局默认：{prefix}设置发言榜头衔周期 全局 星期"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            reset_aliases = {"跟随全局", "重置", "清除", "取消", "reset", "follow_global"}
            if group_id and (raw_arg.lower() in reset_aliases or raw_arg in reset_aliases):
                self.plugin_config.upsert_group_rule(
                    group_id, unified_msg_origin=umo, llm_refresh_period="follow_global"
                )
                await self._persist_group_rules_config()
                global_curr = normalize_refresh_period(getattr(self.plugin_config, "llm_refresh_period", "daily"))
                global_label = REFRESH_PERIOD_LABELS.get(global_curr, global_curr)
                yield event.plain_result(
                    f"✅ 已恢复本群头衔刷新周期为跟随全局默认：{global_label}"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            tokens = raw_arg.split()
            is_global_target = (not group_id) or (
                len(tokens) >= 2 and tokens[0] in {"全局", "所有群", "global"}
            )
            period_token = " ".join(tokens[1:]).strip() if (len(tokens) >= 2 and tokens[0] in {"全局", "所有群", "global"}) else raw_arg

            parsed = parse_refresh_period_input(period_token)
            if parsed is None:
                yield event.plain_result(
                    "❌ 未识别该刷新周期！可用参数：天（或 每日）、星期（或 周/每周）、月（或 每月）、增量、跟随全局"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            label = REFRESH_PERIOD_LABELS.get(parsed, parsed)
            if is_global_target:
                self.plugin_config.llm_refresh_period = parsed
                await self._persist_group_rules_config(extra_top_keys={"llm_refresh_period": parsed})
                yield event.plain_result(f"✅ 全局默认头衔自动刷新周期已设置为：{label}")
            else:
                self.plugin_config.upsert_group_rule(
                    group_id, unified_msg_origin=umo, llm_refresh_period=parsed
                )
                await self._persist_group_rules_config()
                yield event.plain_result(f"✅ 本群专属头衔自动刷新周期已设置为：{label}")
            async for result in self._yield_stop_command_event(event):
                yield result

        except Exception as e:
            self.logger.error(f"设置头衔刷新周期失败: {e}", exc_info=True)
            yield event.plain_result("设置失败,请稍后重试")
            async for result in self._yield_stop_command_event(event):
                yield result

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜趋势", alias={"设置排行榜趋势"})
    async def set_group_rank_trend_cmd(self, event: AstrMessageEvent, trend_arg: str = ""):
        """为当前群单独设置排行榜趋势开关与总榜趋势统计天数"""
        try:
            event.should_call_llm(False)
            group_id = str(event.get_group_id() or "").strip()
            if not group_id:
                yield event.plain_result("无法获取群组信息,请在群聊中使用此命令！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            umo = getattr(event, "unified_msg_origin", "") or self.group_unified_msg_origins.get(group_id, "")
            raw_arg = str(trend_arg or "").strip()
            if hasattr(event, "message_str") and event.message_str:
                parts = event.message_str.split(maxsplit=1)
                if len(parts) > 1:
                    raw_arg = parts[1].strip()

            prefix = (self._get_wake_prefixes() or ["/"])[0]
            eff_cfg = self.plugin_config.resolve_for_group(group_id, umo)
            if not raw_arg:
                state_text = f"开启（总榜近 {eff_cfg.rank_trend_days} 天）" if eff_cfg.rank_trend_enabled else "关闭"
                yield event.plain_result(
                    f"📈 本群当前排行榜趋势：{state_text}\n"
                    f"用法：\n"
                    f"• 开启/关闭本群趋势：{prefix}设置发言榜趋势 开 / 关\n"
                    f"• 设置本群总榜趋势天数：{prefix}设置发言榜趋势 14\n"
                    f"• 恢复跟随全局：{prefix}设置发言榜趋势 跟随全局"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            reset_aliases = {"跟随全局", "重置", "清除", "取消", "reset", "follow_global"}
            if raw_arg.lower() in reset_aliases or raw_arg in reset_aliases:
                self.plugin_config.upsert_group_rule(
                    group_id,
                    unified_msg_origin=umo,
                    rank_trend_enabled="follow_global",
                    rank_trend_days=0,
                )
                await self._persist_group_rules_config()
                yield event.plain_result("✅ 已恢复本群趋势显示与趋势天数为跟随全局默认！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            if raw_arg.isdigit():
                days = int(raw_arg)
                if days < 2 or days > 30:
                    yield event.plain_result("❌ 总榜趋势天数需在 2-30 天之间！")
                    async for result in self._yield_stop_command_event(event):
                        yield result
                    return
                self.plugin_config.upsert_group_rule(
                    group_id,
                    unified_msg_origin=umo,
                    rank_trend_enabled="true",
                    rank_trend_days=days,
                )
                await self._persist_group_rules_config()
                yield event.plain_result(f"✅ 本群趋势显示已开启，且总榜趋势天数已设为近 {days} 天！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            if raw_arg.lower() in self.IMAGE_MODE_ENABLE_ALIASES or raw_arg in {"开启"}:
                self.plugin_config.upsert_group_rule(
                    group_id, unified_msg_origin=umo, rank_trend_enabled="true"
                )
                await self._persist_group_rules_config()
                yield event.plain_result("✅ 本群排行榜趋势显示已单独开启！")
            elif raw_arg.lower() in self.IMAGE_MODE_DISABLE_ALIASES or raw_arg in {"关闭"}:
                self.plugin_config.upsert_group_rule(
                    group_id, unified_msg_origin=umo, rank_trend_enabled="false"
                )
                await self._persist_group_rules_config()
                yield event.plain_result("✅ 本群排行榜趋势显示已单独关闭！")
            else:
                yield event.plain_result("❌ 参数无效！可用：开 / 关 / 2-30（趋势天数）/ 跟随全局")
            async for result in self._yield_stop_command_event(event):
                yield result
        except Exception as e:
            self.logger.error(f"设置本群趋势失败: {e}", exc_info=True)
            yield event.plain_result("设置失败,请稍后重试")
            async for result in self._yield_stop_command_event(event):
                yield result

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜贴表情", alias={"设置贴表情统计"})
    async def set_group_emoji_reaction_cmd(self, event: AstrMessageEvent, arg: str = ""):
        """为当前群单独设置是否将贴表情回应计入发言次数"""
        try:
            event.should_call_llm(False)
            group_id = str(event.get_group_id() or "").strip()
            if not group_id:
                yield event.plain_result("无法获取群组信息,请在群聊中使用此命令！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            umo = getattr(event, "unified_msg_origin", "") or self.group_unified_msg_origins.get(group_id, "")
            raw_arg = str(arg or "").strip()
            if hasattr(event, "message_str") and event.message_str:
                parts = event.message_str.split(maxsplit=1)
                if len(parts) > 1:
                    raw_arg = parts[1].strip()

            prefix = (self._get_wake_prefixes() or ["/"])[0]
            eff_cfg = self.plugin_config.resolve_for_group(group_id, umo)
            if not raw_arg:
                state_text = "计入发言次数" if eff_cfg.count_emoji_reactions else "不计入发言次数"
                yield event.plain_result(
                    f"😊 本群当前贴表情消息统计：{state_text}\n"
                    f"用法：{prefix}设置发言榜贴表情 开 / 关 / 跟随全局"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            reset_aliases = {"跟随全局", "重置", "清除", "取消", "reset", "follow_global"}
            if raw_arg.lower() in reset_aliases or raw_arg in reset_aliases:
                self.plugin_config.upsert_group_rule(
                    group_id, unified_msg_origin=umo, count_emoji_reactions="follow_global"
                )
                await self._persist_group_rules_config()
                yield event.plain_result("✅ 已恢复本群贴表情统计开关为跟随全局默认！")
            elif raw_arg.lower() in self.IMAGE_MODE_ENABLE_ALIASES or raw_arg in {"开启", "计入"}:
                self.plugin_config.upsert_group_rule(
                    group_id, unified_msg_origin=umo, count_emoji_reactions="true"
                )
                await self._persist_group_rules_config()
                yield event.plain_result("✅ 本群已单独开启贴表情消息计入发言次数！")
            elif raw_arg.lower() in self.IMAGE_MODE_DISABLE_ALIASES or raw_arg in {"关闭", "不计入"}:
                self.plugin_config.upsert_group_rule(
                    group_id, unified_msg_origin=umo, count_emoji_reactions="false"
                )
                await self._persist_group_rules_config()
                yield event.plain_result("✅ 本群已单独关闭贴表情消息计入发言次数！")
            else:
                yield event.plain_result("❌ 参数无效！可用：开 / 关 / 跟随全局")
            async for result in self._yield_stop_command_event(event):
                yield result
        except Exception as e:
            self.logger.error(f"设置本群贴表情统计失败: {e}", exc_info=True)
            yield event.plain_result("设置失败,请稍后重试")
            async for result in self._yield_stop_command_event(event):
                yield result

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜头衔名额", alias={"设置头衔名额", "设置头衔前几名", "设置头衔人数"})
    async def set_llm_title_top_n_cmd(self, event: AstrMessageEvent, top_n_arg: str = ""):
        """设置仅对排行榜前 N 名生成/刷新头衔（默认对当前群独立生效，支持 0/全部、跟随全局 或 全局 <数字>）"""
        try:
            event.should_call_llm(False)
            group_id = str(event.get_group_id() or "").strip()
            umo = (
                getattr(event, "unified_msg_origin", "")
                or (self.group_unified_msg_origins.get(group_id, "") if group_id else "")
            )
            raw_arg = str(top_n_arg or "").strip()
            if hasattr(event, "message_str") and event.message_str:
                parts = event.message_str.split(maxsplit=1)
                if len(parts) > 1:
                    raw_arg = parts[1].strip()

            prefix = (self._get_wake_prefixes() or ["/"])[0]
            eff_cfg = (
                self.plugin_config.resolve_for_group(group_id, umo)
                if group_id
                else self.plugin_config
            )
            curr_n = max(0, int(getattr(eff_cfg, "llm_title_top_n", 0) or 0))
            if not raw_arg:
                curr_desc = f"仅前 {curr_n} 名" if curr_n > 0 else f"全部上榜成员（前 {eff_cfg.rand} 名）"
                yield event.plain_result(
                    f"🏅 本群当前头衔刷新名额：{curr_desc}\n"
                    f"用法示例：\n"
                    f"• 仅前 10 名刷新头衔：{prefix}设置发言榜头衔名额 10\n"
                    f"• 恢复跟随全局：{prefix}设置发言榜头衔名额 跟随全局\n"
                    f"• 修改全局默认（0 = 全部上榜成员）：{prefix}设置发言榜头衔名额 全局 10"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            reset_aliases = {"跟随全局", "重置", "清除", "取消", "reset", "follow_global"}
            if group_id and (raw_arg.lower() in reset_aliases or raw_arg in reset_aliases):
                self.plugin_config.upsert_group_rule(
                    group_id, unified_msg_origin=umo, llm_title_top_n=0
                )
                await self._persist_group_rules_config()
                g_n = max(0, int(getattr(self.plugin_config, "llm_title_top_n", 0) or 0))
                g_desc = f"仅前 {g_n} 名" if g_n > 0 else "全部上榜成员（不额外限制）"
                yield event.plain_result(f"✅ 已恢复本群头衔刷新名额为跟随全局默认：{g_desc}")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            tokens = raw_arg.split()
            is_global_target = (not group_id) or (
                len(tokens) >= 2 and tokens[0] in {"全局", "所有群", "global"}
            )
            val_token = (
                tokens[1].strip()
                if (len(tokens) >= 2 and tokens[0] in {"全局", "所有群", "global"})
                else raw_arg
            )

            if val_token in {"全部", "不限", "不限制", "all"}:
                num = 0
            elif val_token.isdigit():
                num = int(val_token)
            else:
                yield event.plain_result(
                    "❌ 参数无效！请输入 0-100 的整数（0 表示不限/全部上榜成员），或填「跟随全局」/「全局 10」。"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            if num < 0 or num > 100:
                yield event.plain_result("❌ 名额范围需在 0-100 之间（0 表示不额外限制）！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            if is_global_target:
                self.plugin_config.llm_title_top_n = num
                await self._persist_group_rules_config(extra_top_keys={"llm_title_top_n": num})
                desc = f"仅前 {num} 名" if num > 0 else "全部上榜成员（不额外限制）"
                yield event.plain_result(f"✅ 全局默认头衔刷新名额已设置为：{desc}")
            else:
                if num == 0:
                    # 单群设 0 相当于跟随全局；若全局本身 > 0 而希望单群放开全部上榜，直接设为 eff_cfg.rand
                    g_n = max(0, int(getattr(self.plugin_config, "llm_title_top_n", 0) or 0))
                    if g_n > 0:
                        target_val = max(1, min(100, int(eff_cfg.rand or 20)))
                        self.plugin_config.upsert_group_rule(
                            group_id, unified_msg_origin=umo, llm_title_top_n=target_val
                        )
                        await self._persist_group_rules_config()
                        yield event.plain_result(
                            f"✅ 本群头衔刷新名额已单独设为前 {target_val} 名（覆盖全局前 {g_n} 名限制）！"
                        )
                    else:
                        self.plugin_config.upsert_group_rule(
                            group_id, unified_msg_origin=umo, llm_title_top_n=0
                        )
                        await self._persist_group_rules_config()
                        yield event.plain_result("✅ 本群头衔刷新名额已设为全部上榜成员（跟随全局默认）！")
                else:
                    self.plugin_config.upsert_group_rule(
                        group_id, unified_msg_origin=umo, llm_title_top_n=num
                    )
                    await self._persist_group_rules_config()
                    yield event.plain_result(
                        f"✅ 本群头衔刷新名额已设置为：仅排行榜前 {num} 名生成/刷新头衔（第 {num + 1} 名起不再刷新与下发）！"
                    )
            async for result in self._yield_stop_command_event(event):
                yield result
        except Exception as e:
            self.logger.error(f"设置头衔刷新名额失败: {e}", exc_info=True)
            yield event.plain_result("设置失败,请稍后重试")
            async for result in self._yield_stop_command_event(event):
                yield result

    # ========== QQ 群原专属头衔自动备份/恢复 与 头衔生成黑名单 ==========

    async def _reconcile_qq_title_backups_and_restores(self, wait_seconds: float = 0.0) -> None:
        """协调 QQ 群原始专属头衔预缓存备份，以及开关关闭/加入头衔黑名单后的自动还原。"""
        if wait_seconds > 0:
            await asyncio.sleep(wait_seconds)
        async with self._qq_title_reconcile_lock:
            try:
                backup_store = getattr(self.data_manager, "qq_title_backup_store", None)
                if backup_store is None:
                    return
                await backup_store.ensure_loaded()

                sync_on = bool(getattr(self.plugin_config, "llm_sync_qq_title", False))
                sync_interval = float(getattr(self.plugin_config, "llm_sync_qq_title_interval", 3) or 0)

                # 1) 若关闭了「同步下发头衔到 QQ 群专属头衔」且存在曾被插件修改过的头衔记录，自动恢复回原头衔
                if not sync_on and backup_store.has_any_plugin_modified():
                    restored = await restore_qq_group_special_titles(
                        context=self.context,
                        backup_store=backup_store,
                        group_umo_map=self.group_unified_msg_origins,
                        delay_seconds=sync_interval,
                    )
                    if restored > 0:
                        self.logger.info(
                            f"✅ 检测到已关闭 QQ 群专属头衔下发，已自动为 {restored} 名群友恢复原始群专属头衔"
                        )

                # 2) 若开启状态下有成员被新加入「头衔生成黑名单」，自动恢复这些黑名单成员的原始群头衔并清理缓存头衔
                if backup_store.has_any_plugin_modified():
                    for gid in list(backup_store.get_modified_groups()):
                        newly_blocked = [
                            uid
                            for uid, _, _ in backup_store.get_modified_users_in_group(gid)
                            if self.plugin_config.is_user_title_blocked(uid, gid)
                        ]
                        if newly_blocked:
                            restored_blk = await restore_qq_group_special_titles(
                                context=self.context,
                                backup_store=backup_store,
                                group_id=gid,
                                user_ids=newly_blocked,
                                group_umo_map=self.group_unified_msg_origins,
                                delay_seconds=sync_interval,
                            )
                            for uid in newly_blocked:
                                await self._clear_user_persisted_llm_title(gid, uid)
                            if restored_blk > 0:
                                self.logger.info(
                                    f"✅ 已自动为群 {gid} 头衔黑名单中的 {restored_blk} 名成员恢复原始群专属头衔"
                                )

                # 3) 预先缓存备份机器人作为群主的所有 QQ 群原专属头衔（开启下发头衔前即提前备份就绪）
                clients = resolve_aiocqhttp_clients(context=self.context)
                if not clients:
                    return

                candidate_gids: Set[str] = set()
                for client in clients:
                    api_obj = getattr(client, "api", None)
                    call_fn = getattr(api_obj, "call_action", None) or getattr(client, "call_action", None)
                    if not callable(call_fn):
                        continue
                    wsr_map = getattr(client, "_wsr_api_clients", None)
                    param_candidates = [{}]
                    if isinstance(wsr_map, dict) and wsr_map:
                        param_candidates = [
                            {"self_id": int(str(sid).strip())}
                            for sid in list(wsr_map.keys())
                            if str(sid).strip().isdigit()
                        ] or [{}]
                    for extra_params in param_candidates:
                        try:
                            grp_list = await call_fn("get_group_list", **extra_params)
                            if isinstance(grp_list, dict) and isinstance(grp_list.get("data"), list):
                                grp_list = grp_list["data"]
                            if isinstance(grp_list, list):
                                for grp in grp_list:
                                    if isinstance(grp, dict) and grp.get("group_id"):
                                        candidate_gids.add(str(grp["group_id"]).strip())
                        except Exception:
                            continue

                if not candidate_gids:
                    for key in list(self.group_unified_msg_origins.keys()):
                        if str(key).strip().isdigit():
                            candidate_gids.add(str(key).strip())

                backed_groups = 0
                backed_members = 0
                for gid in sorted(candidate_gids):
                    res = await snapshot_qq_group_original_titles(
                        context=self.context,
                        group_id=gid,
                        backup_store=backup_store,
                        unified_msg_origin=self.group_unified_msg_origins.get(gid, ""),
                        # 尚未开启同步开关时保持与群主在 QQ 内的最新手动头衔同步；已开启后仅补充新入群未备份成员
                        overwrite_unmodified=(not sync_on),
                    )
                    if res.get("ok") and res.get("updated", 0) > 0:
                        backed_groups += 1
                        backed_members += int(res.get("updated", 0))

                if backed_groups > 0:
                    self.logger.info(
                        f"✅ 已预先缓存备份 {backed_groups} 个群主群共 {backed_members} 名成员的原始 QQ 群专属头衔"
                    )
            except Exception as e:
                self.logger.debug(f"协调 QQ 群专属头衔备份与恢复跳过: {e}")

    async def _persist_title_blacklist_config(self) -> None:
        """持久化头衔生成黑名单到插件配置及 AstrBot WebUI 配置。"""
        config = self.plugin_config
        self.data_manager.set_plugin_config(config)
        await self.data_manager.save_config(config)
        if self.config is not None:
            try:
                if hasattr(self.config, "__setitem__"):
                    self.config["llm_title_blocked_users"] = list(config.llm_title_blocked_users)
                if hasattr(self.config, "save_config"):
                    res = self.config.save_config()
                    if hasattr(res, "__await__"):
                        await res
            except Exception as e:
                self.logger.warning(f"同步保存 AstrBot 头衔生成黑名单失败: {e}")

    async def _clear_user_persisted_llm_title(self, group_id: str, user_id: str) -> bool:
        """清除指定用户在群统计文件中的持久化 LLM 头衔。"""
        try:
            group_data = await self.data_manager.get_group_data(group_id)
            if not group_data:
                return False
            changed = False
            for u in group_data:
                if str(u.user_id) == str(user_id):
                    if u.llm_title or u.llm_title_color or u.display_title:
                        u.llm_title = None
                        u.llm_title_color = None
                        u.display_title = None
                        u.display_title_color = None
                        u.llm_title_style = None
                        u.llm_title_updated_date = None
                        changed = True
            if changed:
                await self.data_manager.save_group_data(group_id, group_data)
            return changed
        except Exception as e:
            self.logger.debug(f"清理用户 {user_id} 持久化头衔失败: {e}")
            return False

    @staticmethod
    def _is_event_admin(event: AstrMessageEvent) -> bool:
        is_admin_fn = getattr(event, "is_admin", None)
        if callable(is_admin_fn):
            try:
                return bool(is_admin_fn())
            except Exception:
                pass
        return str(getattr(event, "role", "")).lower() == "admin"

    @staticmethod
    def _parse_title_blacklist_target(
        event: AstrMessageEvent,
        raw_arg: str = "",
    ) -> tuple[str, bool, bool]:
        """解析头衔黑名单指令目标，返回 ``(target_uid, is_global_scope, is_self)``。"""
        sender_id = str(event.get_sender_id() or "").strip()
        text = str(raw_arg or "").strip()
        if not text and hasattr(event, "message_str") and event.message_str:
            parts = event.message_str.split(maxsplit=1)
            if len(parts) > 1:
                text = parts[1].strip()

        is_global = False
        tokens = text.split()
        filtered_tokens = []
        for tok in tokens:
            if tok.lower() in {"全局", "所有群", "global", "all"}:
                is_global = True
            else:
                filtered_tokens.append(tok)
        rem_text = " ".join(filtered_tokens).strip()

        target_uid = ""
        # 1) 优先从消息链提取 @ 目标
        msg_obj = getattr(event, "message_obj", None)
        msg_chain = getattr(msg_obj, "message", None) or []
        for comp in msg_chain:
            qq_val = getattr(comp, "qq", None)
            if qq_val is not None and str(qq_val).strip() and str(qq_val).strip().lower() != "all":
                target_uid = str(qq_val).strip()
                break

        # 2) 从文本提取 QQ 号 / 用户 ID
        if not target_uid and rem_text:
            m = re.search(r'qq="?(\d+)"?', rem_text)
            if m:
                target_uid = m.group(1)
            else:
                cleaned = rem_text.replace("@", "").strip()
                if cleaned:
                    target_uid = cleaned

        if not target_uid:
            target_uid = sender_id
        return target_uid, is_global, (target_uid == sender_id)

    @filter.command("屏蔽头衔", alias={"不想玩头衔", "关闭我的头衔", "退出头衔"})
    async def opt_out_llm_title_cmd(self, event: AstrMessageEvent, target_arg: str = ""):
        """群友自助退出头衔生成与下发（管理员亦可 @他人 代为加入头衔黑名单）"""
        try:
            event.should_call_llm(False)
            group_id = str(event.get_group_id() or "").strip()
            if not group_id:
                yield event.plain_result("请在群聊中使用此命令！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            target_uid, is_global, is_self = self._parse_title_blacklist_target(event, target_arg)
            if not target_uid:
                yield event.plain_result("无法识别目标用户！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            if not is_self and not self._is_event_admin(event):
                prefix = (self._get_wake_prefixes() or ["/"])[0]
                yield event.plain_result(
                    f"❌ 仅管理员可将其他群友加入头衔黑名单！\n"
                    f"💡 若你想关闭自己的头衔，直接发送「{prefix}不想玩头衔」即可。"
                )
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            scope_gid = "" if is_global else group_id
            self.plugin_config.add_title_blocked_user(target_uid, scope_gid)
            await self._persist_title_blacklist_config()
            await self._clear_user_persisted_llm_title(group_id, target_uid)

            # 若该成员此前已被插件下发过 QQ 群专属头衔，立即为其恢复备份的原头衔
            umo = getattr(event, "unified_msg_origin", "") or self.group_unified_msg_origins.get(group_id, "")
            backup_store = getattr(self.data_manager, "qq_title_backup_store", None)
            restored = 0
            if backup_store is not None:
                restored = await restore_qq_group_special_titles(
                    context=self.context,
                    backup_store=backup_store,
                    group_id=None if is_global else group_id,
                    user_ids=[target_uid],
                    unified_msg_origin="" if is_global else umo,
                    group_umo_map=self.group_unified_msg_origins,
                    event=None if is_global else event,
                )

            prefix = (self._get_wake_prefixes() or ["/"])[0]
            scope_label = "所有群聊" if is_global else "本群"
            restore_note = "，并已恢复原有 QQ 群专属头衔" if restored > 0 else ""
            if is_self:
                yield event.plain_result(
                    f"✅ 已为你屏蔽{scope_label}的发言榜头衔生成与下发（不影响正常发言统计与排行）{restore_note}。\n"
                    f"💡 随时发送「{prefix}开启我的头衔」即可重新参与！"
                )
            else:
                yield event.plain_result(
                    f"✅ 已将用户 {target_uid} 加入{scope_label}头衔生成黑名单{restore_note}！"
                )
            async for result in self._yield_stop_command_event(event):
                yield result
        except Exception as e:
            self.logger.error(f"加入头衔黑名单失败: {e}", exc_info=True)
            yield event.plain_result("操作失败，请稍后重试！")
            async for result in self._yield_stop_command_event(event):
                yield result

    @filter.command("取消屏蔽头衔", alias={"开启我的头衔", "参与头衔", "恢复我的头衔"})
    async def opt_in_llm_title_cmd(self, event: AstrMessageEvent, target_arg: str = ""):
        """群友自助重新开启头衔生成（管理员亦可 @他人 移出头衔黑名单）"""
        try:
            event.should_call_llm(False)
            group_id = str(event.get_group_id() or "").strip()
            if not group_id:
                yield event.plain_result("请在群聊中使用此命令！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            target_uid, _, is_self = self._parse_title_blacklist_target(event, target_arg)
            if not target_uid:
                yield event.plain_result("无法识别目标用户！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            if not is_self and not self._is_event_admin(event):
                yield event.plain_result("❌ 仅管理员可将其他群友移出头衔黑名单！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            removed = self.plugin_config.remove_title_blocked_user(
                target_uid, group_id, remove_global=True
            )
            if removed:
                await self._persist_title_blacklist_config()

            if is_self:
                if removed:
                    yield event.plain_result("✅ 已为你重新开启发言榜头衔功能，下次刷新头衔时将自动为你生成！")
                else:
                    yield event.plain_result("💡 你当前不在头衔黑名单中，无需重复开启。")
            else:
                if removed:
                    yield event.plain_result(f"✅ 已将用户 {target_uid} 移出头衔生成黑名单！")
                else:
                    yield event.plain_result(f"💡 用户 {target_uid} 当前不在头衔生成黑名单中。")
            async for result in self._yield_stop_command_event(event):
                yield result
        except Exception as e:
            self.logger.error(f"移出头衔黑名单失败: {e}", exc_info=True)
            yield event.plain_result("操作失败，请稍后重试！")
            async for result in self._yield_stop_command_event(event):
                yield result

    @filter.command("头衔黑名单", alias={"查看头衔黑名单"})
    async def show_title_blacklist_cmd(self, event: AstrMessageEvent):
        """查看本群当前生效的头衔生成黑名单"""
        event.should_call_llm(False)
        group_id = str(event.get_group_id() or "").strip()
        if not group_id:
            yield event.plain_result("请在群聊中使用此命令！")
            async for result in self._yield_stop_command_event(event):
                yield result
            return

        group_data = await self.data_manager.get_group_data(group_id) or []
        nick_map = {str(u.user_id): u.nickname for u in group_data}
        group_scoped: list[str] = []
        global_scoped: list[str] = []
        for entry in self.plugin_config.llm_title_blocked_users:
            scope_grp, uid = self.plugin_config._split_scoped_title_block_entry(entry)
            if not uid:
                continue
            disp = f"{nick_map[uid]} ({uid})" if uid in nick_map else uid
            if not scope_grp:
                global_scoped.append(disp)
            elif self.plugin_config.is_user_title_blocked(uid, group_id):
                group_scoped.append(disp)

        prefix = (self._get_wake_prefixes() or ["/"])[0]
        lines = ["🚫 本群头衔生成黑名单（不影响正常发言统计与上榜）", "━━━━━━━━━━━━━━"]
        if not group_scoped and not global_scoped:
            lines.append("• 当前暂无成员屏蔽头衔功能")
        else:
            if group_scoped:
                lines.append("• 本群屏蔽：" + "、".join(group_scoped))
            if global_scoped:
                lines.append("• 全局屏蔽：" + "、".join(global_scoped))
        lines.extend([
            "━━━━━━━━━━━━━━",
            f"💡 群友自助退出：{prefix}不想玩头衔  |  重新参与：{prefix}开启我的头衔",
            f"💡 管理员管理：{prefix}屏蔽头衔 @某人  |  {prefix}取消屏蔽头衔 @某人",
        ])
        yield event.plain_result("\n".join(lines))
        async for result in self._yield_stop_command_event(event):
            yield result

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("备份群头衔", alias={"备份专属头衔"})
    async def manual_backup_qq_titles_cmd(self, event: AstrMessageEvent):
        """手动备份本群所有未被插件覆盖成员的原始 QQ 群专属头衔"""
        try:
            event.should_call_llm(False)
            group_id = str(event.get_group_id() or "").strip()
            if not group_id:
                yield event.plain_result("请在群聊中使用此命令！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            backup_store = getattr(self.data_manager, "qq_title_backup_store", None)
            umo = getattr(event, "unified_msg_origin", "") or self.group_unified_msg_origins.get(group_id, "")
            res = await snapshot_qq_group_original_titles(
                context=self.context,
                group_id=group_id,
                backup_store=backup_store,
                unified_msg_origin=umo,
                event=event,
                overwrite_unmodified=True,
            )
            if not res.get("ok"):
                reason = res.get("reason", "")
                if reason in {"admin", "member"}:
                    yield event.plain_result(
                        f"⚠️ 备份跳过：机器人在本群身份为「{reason}」（仅机器人为 QQ 群主时才可管理与备份恢复专属头衔）。"
                    )
                else:
                    yield event.plain_result("⚠️ 当前平台不支持 QQ 群专属头衔管理，或机器人非群主。")
            else:
                summary = backup_store.get_group_backup_summary(group_id)
                yield event.plain_result(
                    f"✅ 本群原始 QQ 群专属头衔备份完成！\n"
                    f"• 已缓存成员：{summary['total_backed_up']} 人（其中原有专属头衔 {summary['with_nonempty_original']} 人）\n"
                    f"• 当前正使用插件头衔：{summary['currently_plugin_modified']} 人（受写保护，原头衔不会被覆盖）"
                )
            async for result in self._yield_stop_command_event(event):
                yield result
        except Exception as e:
            self.logger.error(f"手动备份群头衔失败: {e}", exc_info=True)
            yield event.plain_result("备份失败，请稍后重试！")
            async for result in self._yield_stop_command_event(event):
                yield result

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("恢复群头衔", alias={"恢复原头衔", "还原群头衔"})
    async def manual_restore_qq_titles_cmd(self, event: AstrMessageEvent):
        """将本群被插件修改过的 QQ 群专属头衔一键恢复为备份的原头衔"""
        try:
            event.should_call_llm(False)
            group_id = str(event.get_group_id() or "").strip()
            if not group_id:
                yield event.plain_result("请在群聊中使用此命令！")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            backup_store = getattr(self.data_manager, "qq_title_backup_store", None)
            await backup_store.ensure_loaded()
            pending = backup_store.get_modified_users_in_group(group_id)
            if not pending:
                yield event.plain_result("💡 本群当前没有需要恢复的插件下发头衔记录。")
                async for result in self._yield_stop_command_event(event):
                    yield result
                return

            umo = getattr(event, "unified_msg_origin", "") or self.group_unified_msg_origins.get(group_id, "")
            sync_interval = float(getattr(self.plugin_config, "llm_sync_qq_title_interval", 3) or 0)
            restored = await restore_qq_group_special_titles(
                context=self.context,
                backup_store=backup_store,
                group_id=group_id,
                unified_msg_origin=umo,
                group_umo_map=self.group_unified_msg_origins,
                event=event,
                delay_seconds=sync_interval,
            )
            if restored > 0:
                yield event.plain_result(
                    f"✅ 已成功为本群 {restored}/{len(pending)} 名成员恢复原始 QQ 群专属头衔！"
                )
            else:
                yield event.plain_result(
                    "⚠️ 恢复未成功，请确认机器人在本群仍为 QQ 群主身份且连接正常。"
                )
            async for result in self._yield_stop_command_event(event):
                yield result
        except Exception as e:
            self.logger.error(f"手动恢复群头衔失败: {e}", exc_info=True)
            yield event.plain_result("恢复失败，请稍后重试！")
            async for result in self._yield_stop_command_event(event):
                yield result
    
    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("清除发言榜单")
    async def clear_message_ranking(self, event: AstrMessageEvent):
        """清除发言榜单"""
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            group_id = event.get_group_id()
            if not group_id:
                yield event.plain_result("无法获取群组信息,请在群聊中使用此命令！")
                return
            group_id = str(group_id)
            
            success = await self.data_manager.clear_group_data(group_id)
            
            if success:
                yield event.plain_result("本群发言榜单已清除！")
            else:
                yield event.plain_result("清除榜单失败,请稍后重试！")
            
        except (IOError, OSError, FileNotFoundError) as e:
            self.logger.error(f"清除榜单失败: {e}")
            yield event.plain_result("清除榜单失败,请稍后重试！")
    
    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("刷新发言榜群成员缓存")
    async def refresh_group_members_cache(self, event: AstrMessageEvent):
        """刷新群成员列表缓存"""
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            group_id = event.get_group_id()
            if not group_id:
                yield event.plain_result("无法获取群组信息,请在群聊中使用此命令！")
                return
            group_id = str(group_id)
            
            # 使用 MemberCacheManager 刷新缓存
            success = await self.member_cache.refresh_group_cache(event, group_id)
            
            if success:
                yield event.plain_result("群成员缓存和字典缓存已刷新！")
            else:
                yield event.plain_result("刷新缓存失败,请稍后重试！")
            
        except Exception as e:
            self.logger.error(f"刷新群成员缓存失败: {e}", exc_info=True)
            yield event.plain_result("刷新缓存失败,请稍后重试！")
    
    @filter.command("发言榜缓存状态")
    async def show_cache_status(self, event: AstrMessageEvent):
        """显示缓存状态"""
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            # 获取数据管理器缓存统计
            cache_stats = await self.data_manager.get_cache_stats()
            
            # 获取成员缓存管理器统计
            member_cache_stats = self.member_cache.get_cache_stats()
            
            status_msg = [
                "📊 缓存状态报告",
                "━━━━━━━━━━━━━━",
                f"💾 数据缓存: {cache_stats['data_cache_size']}/{cache_stats['data_cache_maxsize']}",
                f"⚙️ 配置缓存: {cache_stats['config_cache_size']}/{cache_stats['config_cache_maxsize']}",
                f"👥 群成员缓存: {member_cache_stats['members_cache_size']}/{member_cache_stats['members_cache_maxsize']}",
                f"📖 字典缓存: {member_cache_stats['dict_cache_size']}",
                "━━━━━━━━━━━━━━",
                "🕐 数据缓存TTL: 5分钟",
                "🕐 配置缓存TTL: 1分钟", 
                "🕐 群成员缓存TTL: 5分钟"
            ]
            
            yield event.plain_result('\n'.join(status_msg))
            
        except Exception as e:
            self.logger.error(f"显示缓存状态失败: {e}", exc_info=True)
            yield event.plain_result("获取缓存状态失败,请稍后重试！")
    
    # ========== 私有方法 ==========
    
    # ========== 定时功能管理命令 ==========
    
    @filter.command("发言榜定时状态")
    async def timer_status(self, event: AstrMessageEvent):
        """查看定时任务状态"""
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            # 获取当前配置（使用转换后的配置）
            config = self.plugin_config
            
            # 构建状态信息
            status_lines = [
                "📊 定时任务状态",
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
                "",
                "🔧 基础设置",
                f"┌─ 定时功能: {'✅ 已启用' if config.timer_enabled else '❌ 已禁用'}",
                f"├─ 推送时间: {config.timer_push_time}",
                f"├─ 排行榜类型: {self._get_rank_type_text(config.timer_rank_type)}",
                f"├─ 推送模式: {'图片' if config.if_send_pic else '文字'}",
                f"└─ 显示人数: {config.rand} 人",
                "",
                "🎯 目标群组"
            ]
            
            # 添加目标群组信息
            enabled_push_tasks = [
                t
                for t in getattr(config, "timer_tasks", [])
                if getattr(t, "enabled", False) and getattr(t, "push_enabled", True)
            ]
            has_all_groups_task = any(t.is_all_groups_rule() for t in enabled_push_tasks)
            if has_all_groups_task:
                known_count = len(
                    {
                        k
                        for k, v in self.group_unified_msg_origins.items()
                        if ":" not in str(k) and ":group" in str(v).lower()
                    }
                )
                status_lines.append(
                    f"┌─ 🌐 全部群聊统一推送（已自动检测 {known_count} 个群聊会话） ✅"
                )
            if config.timer_target_groups:
                for i, raw_group in enumerate(config.timer_target_groups, 1):
                    raw_str = str(raw_group).strip()
                    gid = raw_str.rsplit(":", 1)[-1] if ":" in raw_str else raw_str
                    gname = self._web_group_name_cache.get(gid, "")
                    origin_ok = (raw_str in self.group_unified_msg_origins) or (gid in self.group_unified_msg_origins) or (":" in raw_str)
                    origin_status = "✅" if origin_ok else "❌"
                    disp = f"{gname} ({gid})" if gname and gname != gid else raw_str
                    status_lines.append(f"┌─ {i}. {disp} {origin_status}")
                status_lines.append("└─ 💡 会话标识状态: ✅已就绪/❌待收集")
            elif not has_all_groups_task:
                status_lines.append("┌─ ⚠️ 未设置任何目标群组")
                status_lines.append("└─ 💡 可在插件配置页直接勾选已存在群聊（或开启应用到全部群聊）")
            
            # 添加定时任务状态
            if self.timer_manager:
                timer_status = await self.timer_manager.get_status()
                status_lines.extend([
                    "",
                    "⏰ 任务状态",
                    f"┌─ 运行状态: {self._get_status_text(timer_status['status'])}",
                    f"├─ 下次推送: {timer_status['next_push_time'] or '未设置'}",
                    f"└─ 剩余时间: {timer_status['time_until_next'] or 'N/A'}"
                ])
            
            yield event.plain_result('\n'.join(status_lines))
            
        except (IOError, OSError, RuntimeError, AttributeError, ValueError, TypeError, ConnectionError, asyncio.TimeoutError) as e:
            self.logger.error(f"获取定时状态失败: {e}")
            yield event.plain_result("获取定时状态失败，请稍后重试！")
    
    async def _apply_timer_config_update(self, config: PluginConfig) -> bool:
        config.sync_primary_timer_task()
        self.plugin_config = config
        await self.data_manager.save_config(config)
        self.data_manager.set_plugin_config(config)
        if self.config is not None:
            try:
                if hasattr(self.config, "__setitem__"):
                    self.config["timer_tasks"] = [t.to_dict() for t in config.timer_tasks]
                if hasattr(self.config, "save_config"):
                    res = self.config.save_config()
                    if hasattr(res, "__await__"):
                        await res
            except Exception as e:
                self.logger.warning(f"同步保存 AstrBot 定时配置失败: {e}")
        if self.timer_manager:
            success = await self.timer_manager.update_config(config, self.group_unified_msg_origins, force_restart=True)
            if not success:
                self.logger.warning("配置已保存，但定时任务运行态更新失败，可能需要重新加载插件或等待群组 unified_msg_origin 收集完成")
            return success
        return True

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("手动推送发言榜")
    async def manual_push(self, event: AstrMessageEvent):
        """手动推送排行榜"""
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            if not self.timer_manager:
                yield event.plain_result("定时管理器未初始化，无法执行手动推送！")
                return
            
            # 检查TimerManager是否有有效的context
            if not hasattr(self.timer_manager, 'context') or not self.timer_manager.context:
                yield event.plain_result("❌ 定时管理器未完全初始化！\n\n💡 可能的原因：\n• 插件初始化过程中出现异常\n• 上下文信息缺失\n\n🔧 解决方案：\n• 重启机器人或重新加载插件\n• 检查插件配置是否正确")
                return
            
            # 使用当前转换的配置而不是从文件读取
            config = self.plugin_config
            has_any_push_target = bool(config.timer_target_groups) or any(
                getattr(t, "enabled", False)
                and getattr(t, "push_enabled", True)
                and (t.is_all_groups_rule() or bool(t.target_groups))
                for t in getattr(config, "timer_tasks", [])
            )
            if not has_any_push_target:
                yield event.plain_result("未设置目标群组，请先在插件配置页选择目标群聊（或开启应用到全部群聊），或使用 #设置发言榜定时群组！")
                return
            
            # 执行手动推送
            yield event.plain_result("正在执行手动推送，请稍候...")
            
            success = await self.timer_manager.manual_push(config)
            
            if success:
                yield event.plain_result("✅ 手动推送执行成功！")
            else:
                yield event.plain_result("❌ 手动推送执行失败！\n\n💡 可能的原因：\n• 目标群组暂无发言数据\n• 群组ID配置错误\n• 机器人缺少群组发言权限\n\n🔧 解决方案：\n• 确认目标群组已有统计数据\n• 检查定时推送群组配置\n• 检查机器人是否有群组发言权限")
            
        except (AttributeError, TypeError, RuntimeError, ValueError, KeyError, ConnectionError, asyncio.TimeoutError) as e:
            self.logger.error(f"处理手动推送请求失败: {e}")
            yield event.plain_result("处理请求失败，请稍后重试！")
    
    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜定时时间")
    async def set_timer_time(self, event: AstrMessageEvent):
        """设置定时推送时间
        
        自动设置当前群组为定时群组并启用定时功能
        """
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            # 获取参数
            args = event.message_str.split()[1:] if hasattr(event, 'message_str') else []
            
            if not args:
                yield event.plain_result("请指定时间！用法:#设置定时时间 16:12")
                return
            
            time_str = args[0]
            
            # 验证时间格式
            if not self._validate_time_format(time_str):
                yield event.plain_result("时间格式错误！请使用 HH:MM 格式，例如：16:12")
                return
            
            # 获取当前群组ID
            group_id = event.get_group_id()
            if not group_id:
                yield event.plain_result("无法获取当前群组ID！")
                return
            
            # 获取当前配置（使用转换后的配置）
            config = self.plugin_config
            config.timer_push_time = time_str
            
            # 自动设置当前群组为定时群组
            if str(group_id) not in config.timer_target_groups:
                config.timer_target_groups.append(str(group_id))
            
            # 自动启用定时功能
            config.timer_enabled = True
            success = await self._apply_timer_config_update(config)
            rank_type_text = self._get_rank_type_text(config.timer_rank_type)
            if self.timer_manager:
                if success:
                    yield event.plain_result(
                        f"✅ 定时推送设置完成！\n"
                        f"• 推送时间：{time_str}\n"
                        f"• 目标群组：{group_id}\n"
                        f"• 排行榜类型：{rank_type_text}\n"
                        f"• 状态：已启用\n\n"
                        f"💡 提示：如果推送失败，请在群组中发送任意消息以收集unified_msg_origin"
                    )
                else:
                    yield event.plain_result(
                        f"⚠️ 定时推送设置部分完成！\n"
                        f"• 推送时间：{time_str}\n"
                        f"• 目标群组：{group_id}\n"
                        f"• 排行榜类型：{rank_type_text}\n"
                        f"• 状态：配置保存成功，但定时任务启动失败\n\n"
                        f"💡 提示：如果推送失败，请在群组中发送任意消息以收集unified_msg_origin"
                    )
            else:
                yield event.plain_result(f"✅ 定时推送配置已保存！\n• 推送时间：{time_str}\n• 目标群组：{group_id}\n• 排行榜类型：{rank_type_text}\n• 状态：配置保存成功\n\n💡 提示：定时管理器未初始化，请检查插件配置")
            
        except (ValueError, IOError, OSError, RuntimeError, AttributeError, TypeError, ConnectionError, asyncio.TimeoutError) as e:
            self.logger.error(f"处理设置定时时间请求失败: {e}")
            yield event.plain_result("处理请求失败，请稍后重试！")
    
    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜定时群组")
    async def set_timer_groups(self, event: AstrMessageEvent):
        """设置定时推送目标群组"""
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            # 获取参数
            args = event.message_str.split()[1:] if hasattr(event, 'message_str') else []
            
            if not args:
                yield event.plain_result("请指定群组ID！用法:#设置发言榜定时群组 123456789 987654321")
                return
            
            # 验证群组ID
            valid_groups = []
            for group_id in args:
                if group_id.isdigit() and len(group_id) >= 5:
                    valid_groups.append(group_id)
                else:
                    yield event.plain_result(f"群组ID格式错误: {group_id}，必须是5位以上数字")
                    return
            
            # 获取当前配置（使用转换后的配置）
            config = self.plugin_config
            config.timer_target_groups = valid_groups
            await self._apply_timer_config_update(config)

            groups_text = "\n".join([f"   • {group_id}" for group_id in valid_groups])
            yield event.plain_result(f"✅ 定时推送目标群组已设置：\n{groups_text}")
            
        except (ValueError, IOError, OSError, RuntimeError, AttributeError, TypeError, ConnectionError, asyncio.TimeoutError) as e:
            self.logger.error(f"处理设置定时群组请求失败: {e}")
            yield event.plain_result("处理请求失败，请稍后重试！")
    
    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("删除发言榜定时群组")
    async def remove_timer_groups(self, event: AstrMessageEvent):
        """删除定时推送目标群组"""
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            # 获取参数
            args = event.message_str.split()[1:] if hasattr(event, 'message_str') else []
            
            # 获取当前配置（使用转换后的配置）
            config = self.plugin_config
            current_groups = config.timer_target_groups
            
            if not args:
                # 清空所有定时群组
                config.timer_target_groups = []
                await self._apply_timer_config_update(config)

                yield event.plain_result("✅ 已清空所有定时推送目标群组")
                return
            
            # 删除指定群组
            groups_to_remove = []
            invalid_groups = []
            
            for group_id in args:
                if group_id.isdigit() and len(group_id) >= 5:
                    groups_to_remove.append(group_id)
                else:
                    invalid_groups.append(group_id)
            
            if invalid_groups:
                yield event.plain_result(f"群组ID格式错误: {', '.join(invalid_groups)}，必须是5位以上数字")
                return
            
            # 从当前群组列表中移除指定群组
            remaining_groups = [group for group in current_groups if group not in groups_to_remove]
            
            # 保存配置
            config.timer_target_groups = remaining_groups
            await self._apply_timer_config_update(config)

            if groups_to_remove:
                removed_text = "\n".join([f"   • {group_id}" for group_id in groups_to_remove])
                remaining_text = "\n".join([f"   • {group_id}" for group_id in remaining_groups]) if remaining_groups else "   无"
                yield event.plain_result(f"✅ 已删除定时推送目标群组：\n{removed_text}\n\n📋 剩余群组：\n{remaining_text}")
            else:
                yield event.plain_result("⚠️ 未找到要删除的群组")
            
        except (ValueError, IOError, OSError, RuntimeError, AttributeError, TypeError, ConnectionError, asyncio.TimeoutError) as e:
            self.logger.error(f"处理删除定时群组请求失败: {e}")
            yield event.plain_result("处理请求失败，请稍后重试！")
    
    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("启用发言榜定时")
    async def enable_timer(self, event: AstrMessageEvent):
        """启用定时推送功能"""
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            # 获取当前配置（使用转换后的配置）
            config = self.plugin_config
            
            # 检查配置
            if not config.timer_target_groups:
                yield event.plain_result("请先设置目标群组！用法:#设置定时群组 群组ID")
                return
            
            # 启用定时功能
            config.timer_enabled = True
            success = await self._apply_timer_config_update(config)

            if self.timer_manager:
                if success:
                    yield event.plain_result("✅ 定时推送功能已启用！")
                else:
                    yield event.plain_result("⚠️ 定时推送功能启用失败，请检查配置！")
            else:
                yield event.plain_result("⚠️ 定时管理器未初始化！")
            
        except (IOError, OSError, RuntimeError, AttributeError, ValueError, TypeError, ConnectionError, asyncio.TimeoutError) as e:
            self.logger.error(f"处理启用定时请求失败: {e}")
            yield event.plain_result("处理请求失败，请稍后重试！")
    
    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("禁用发言榜定时")
    async def disable_timer(self, event: AstrMessageEvent):
        """禁用定时推送功能"""
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            # 获取当前配置（使用转换后的配置）
            config = self.plugin_config
            
            # 禁用定时功能
            config.timer_enabled = False
            await self._apply_timer_config_update(config)

            yield event.plain_result("✅ 定时推送功能已禁用！")
            
        except (IOError, OSError, RuntimeError, AttributeError, ValueError, TypeError, ConnectionError, asyncio.TimeoutError) as e:
            self.logger.error(f"处理禁用定时请求失败: {e}")
            yield event.plain_result("处理请求失败，请稍后重试！")
    
    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("设置发言榜定时类型")
    async def set_timer_type(self, event: AstrMessageEvent):
        """设置定时推送的排行榜类型"""
        try:
            # 阻止指令执行后框架默认再调用一次 LLM 回复（避免无谓消耗 token）
            event.should_call_llm(False)
            # 获取参数
            args = event.message_str.split()[1:] if hasattr(event, 'message_str') else []
            
            if not args:
                yield event.plain_result("请指定排行榜类型！用法:#设置定时类型 total/daily/week/month")
                return
            
            rank_type = args[0].lower()
            rank_type_aliases = {
                '总榜': 'total',
                '今日榜': 'daily',
                '日榜': 'daily',
                '昨日榜': 'yesterday',
                '昨日': 'yesterday',
                '昨天': 'yesterday',
                '本周榜': 'weekly',
                '周榜': 'weekly',
                '本月榜': 'monthly',
                '月榜': 'monthly',
                '本年榜': 'yearly',
                '年榜': 'yearly',
                '去年榜': 'lastyear',
                '去年': 'lastyear'
            }
            rank_type = rank_type_aliases.get(rank_type, rank_type)

            # 验证排行榜类型
            valid_types = ['total', 'daily', 'yesterday', 'week', 'weekly', 'month', 'monthly', 'year', 'yearly', 'lastyear', 'last_year']
            if rank_type not in valid_types:
                yield event.plain_result("排行榜类型错误！可用类型: 总榜/今日榜/昨日榜/本周榜/本月榜/本年榜/去年榜")
                return
            
            # 获取当前配置（使用转换后的配置）
            config = self.plugin_config
            config.timer_rank_type = rank_type
            await self._apply_timer_config_update(config)

            type_text = self._get_rank_type_text(rank_type)
            yield event.plain_result(f"✅ 定时推送排行榜类型已设置为 {type_text}！")
            
        except (ValueError, IOError, OSError, RuntimeError, AttributeError, TypeError, ConnectionError, asyncio.TimeoutError) as e:
            self.logger.error(f"处理设置定时类型请求失败: {e}")
            yield event.plain_result("处理请求失败，请稍后重试！")
    
    # ========== 辅助方法 ==========
    
    def _log_operation_result(self, operation_name: str, success: bool, details: str = ""):
        """公共的操作结果日志记录方法，减少代码重复"""
        if success:
            self.logger.info(f"{operation_name}成功{details}")
        else:
            self.logger.warning(f"{operation_name}失败{details}")
    
    @exception_handler(ExceptionConfig(log_exception=True, reraise=True))
    def _get_status_text(self, status: str) -> str:
        """获取状态文本"""
        status_mapping = {
            'stopped': '已停止',
            'running': '运行中',
            'error': '错误',
            'paused': '已暂停'
        }
        return status_mapping.get(status, status)
    
    @exception_handler(ExceptionConfig(log_exception=True, reraise=True))
    def _format_datetime(self, dt_str: str) -> str:
        """格式化日期时间"""
        if not dt_str:
            return '未设置'
        
        try:
            # 解析ISO格式的时间字符串
            dt = datetime.fromisoformat(dt_str.replace('Z', '+00:00'))
            return dt.strftime('%m月%d日 %H:%M')
        except (ValueError, TypeError):
            # 修复：替换过于宽泛的except:为具体异常类型
            return dt_str
    
    @exception_handler(ExceptionConfig(log_exception=True, reraise=True))
    def _validate_time_format(self, time_str: str) -> bool:
        """验证时间格式"""
        # 使用模块级别导入的 re 模块
        pattern = r'^([01]?[0-9]|2[0-3]):[0-5][0-9]$'
        return bool(re.match(pattern, time_str))
    

    @exception_handler(ExceptionConfig(log_exception=True, reraise=True))
    def _get_rank_type_text(self, rank_type: str) -> str:
        """获取排行榜类型的中文描述
        
        Args:
            rank_type: 排行榜类型字符串
            
        Returns:
            str: 排行榜类型的中文描述
        """
        type_mapping = {
            'total': '总排行榜',
            '总榜': '总排行榜',
            'daily': '今日排行榜',
            '今日榜': '今日排行榜',
            '日榜': '今日排行榜',
            'week': '本周排行榜',
            'weekly': '本周排行榜',
            '本周榜': '本周排行榜',
            '周榜': '本周排行榜',
            'month': '本月排行榜',
            'monthly': '本月排行榜',
            '本月榜': '本月排行榜',
            '月榜': '本月排行榜',
            'year': '本年排行榜',
            'yearly': '本年排行榜',
            '本年榜': '本年排行榜',
            '年榜': '本年排行榜',
            'lastyear': '去年排行榜',
            'last_year': '去年排行榜',
            '去年榜': '去年排行榜',
            '去年': '去年排行榜'
        }
        return type_mapping.get(rank_type, rank_type)
