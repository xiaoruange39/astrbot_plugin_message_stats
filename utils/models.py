"""
数据模型定义
定义插件中使用的所有数据结构

此模块仅包含数据模型的定义，不包含业务逻辑或工具函数。
工具函数已拆分到独立的模块中：
- file_utils: 文件操作工具
- date_utils: 日期时间处理工具
"""

import copy
from dataclasses import dataclass, field
from datetime import datetime, date
from typing import List, Optional, Dict, Any, Tuple
from enum import Enum

# 使用框架的日志记录器
from astrbot.api import logger



class RankType(Enum):
    """排行榜类型枚举

    定义了插件支持的排行榜类型，包括总榜、日榜、周榜、月榜、年榜和去年榜。

    Attributes:
        TOTAL (str): 总排行榜，包含历史所有发言统计
        DAILY (str): 日排行榜，仅包含当日发言统计
        WEEKLY (str): 周排行榜，仅包含本周发言统计
        MONTHLY (str): 月排行榜，仅包含本月发言统计
        YEARLY (str): 年排行榜，仅包含本年发言统计
        LAST_YEAR (str): 去年排行榜，仅包含去年全年发言统计

    Example:
        >>> rank_type = RankType.TOTAL
        >>> print(rank_type.value)
        'total'
    """
    TOTAL = "total"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"
    YESTERDAY = "yesterday"
    LAST_YEAR = "lastyear"


@dataclass
class TimerTaskConfig:
    """统一的群组规则与定时推送任务配置（融合按群解耦设置与定时榜单推送）。"""

    FOLLOW_GLOBAL = "follow_global"
    _FOLLOW_GLOBAL_ALIASES = frozenset(
        {"", "follow_global", "global", "default_global", "跟随全局", "跟随全局默认"}
    )
    _WILDCARD_GROUP_TOKENS = frozenset({"*", "all", "全部", "所有群", "全部群聊"})

    __template_key: str = "rank_push"
    rule_name: str = ""
    enabled: bool = True
    apply_to_all_groups: bool = False
    target_groups: List[str] = field(default_factory=list)
    push_enabled: bool = True
    push_time: str = "09:00"
    rank_type: str = "daily"
    # 按群解耦覆盖项（默认 follow_global / 0 表示继承上层或全局默认设置）
    theme: str = "follow_global"
    rand: int = 0
    rank_trend_enabled: str = "follow_global"
    rank_trend_days: int = 0
    count_emoji_reactions: str = "follow_global"
    title_style: str = "follow_global"
    custom_prompt: str = ""
    llm_refresh_period: str = "follow_global"
    llm_title_top_n: int = 0

    @staticmethod
    def dedupe_groups(groups: Any) -> List[str]:
        seen = set()
        deduped = []
        if isinstance(groups, (str, int)):
            groups = [str(groups)]
        if not isinstance(groups, list):
            return deduped
        for group in groups:
            group_id = str(group).strip()
            if group_id and group_id not in seen:
                seen.add(group_id)
                deduped.append(group_id)
        return deduped

    @classmethod
    def normalize_optional_choice(cls, value: Any) -> str:
        text = str(value if value is not None else "").strip()
        if text.lower() in cls._FOLLOW_GLOBAL_ALIASES or text in cls._FOLLOW_GLOBAL_ALIASES:
            return cls.FOLLOW_GLOBAL
        return text

    @classmethod
    def normalize_tri_state_bool(cls, value: Any) -> str:
        if value is None:
            return cls.FOLLOW_GLOBAL
        if isinstance(value, bool):
            return "true" if value else "false"
        text = str(value).strip()
        low = text.lower()
        if low in cls._FOLLOW_GLOBAL_ALIASES or text in cls._FOLLOW_GLOBAL_ALIASES:
            return cls.FOLLOW_GLOBAL
        if low in {"true", "1", "yes", "on"} or text in {"开", "开启", "是", "启用", "计入", "开启趋势显示", "计入发言次数"}:
            return "true"
        if low in {"false", "0", "no", "off"} or text in {"关", "关闭", "否", "禁用", "不计入", "关闭趋势显示", "不计入发言次数"}:
            return "false"
        return cls.FOLLOW_GLOBAL

    @staticmethod
    def normalize_optional_int(value: Any, min_val: int, max_val: int) -> int:
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            return 0
        if parsed <= 0:
            return 0
        return max(min_val, min(max_val, parsed))

    @property
    def template_key(self) -> str:
        return self.__template_key

    def is_all_groups_rule(self) -> bool:
        """判断当前规则是否面向全部群聊生效。"""
        if self.apply_to_all_groups:
            return True
        return any(
            str(g).strip().lower() in self._WILDCARD_GROUP_TOKENS
            or str(g).strip() in self._WILDCARD_GROUP_TOKENS
            for g in self.target_groups
        )

    def matches_group(self, group_id: Any, unified_msg_origin: Any = "") -> bool:
        """判断当前规则是否已启用且命中指定群组（兼容纯群号、UMO 与全群规则）。"""
        if not self.enabled:
            return False
        if self.is_all_groups_rule():
            return True
        if not self.target_groups:
            return False
        query_keys = GroupTitleStyleConfig.extract_group_match_keys(
            group_id
        ) | GroupTitleStyleConfig.extract_group_match_keys(unified_msg_origin)
        if not query_keys:
            return False
        for target in self.target_groups:
            if query_keys & GroupTitleStyleConfig.extract_group_match_keys(target):
                return True
        return False

    def has_custom_overrides(self) -> bool:
        """判断此规则是否包含任何非默认的群解耦配置项。"""
        return bool(
            self.theme != self.FOLLOW_GLOBAL
            or self.rand > 0
            or self.rank_trend_enabled != self.FOLLOW_GLOBAL
            or self.rank_trend_days > 0
            or self.count_emoji_reactions != self.FOLLOW_GLOBAL
            or self.title_style != self.FOLLOW_GLOBAL
            or self.llm_refresh_period != self.FOLLOW_GLOBAL
            or self.llm_title_top_n > 0
            or self.custom_prompt.strip()
        )

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'TimerTaskConfig':
        task = cls()
        if not isinstance(data, dict):
            return task
        template_key = str(data.get("__template_key", "rank_push") or "rank_push").strip() or "rank_push"
        task.__template_key = template_key
        task.rule_name = str(data.get("rule_name", "") or "").strip()
        task.enabled = bool(data.get("enabled", True))
        if "apply_to_all_groups" in data:
            task.apply_to_all_groups = bool(data.get("apply_to_all_groups"))
        else:
            task.apply_to_all_groups = template_key == "all_groups_rule"

        groups = data.get("target_groups", data.get("timer_target_groups", data.get("group_ids", [])))
        task.target_groups = cls.dedupe_groups(groups)

        if "push_enabled" in data:
            task.push_enabled = bool(data.get("push_enabled"))
        else:
            task.push_enabled = template_key not in {"group_override", "group_style"}

        task.push_time = str(data.get("push_time", data.get("timer_push_time", "09:00")) or "09:00")
        task.rank_type = cls.normalize_rank_type(data.get("rank_type", data.get("timer_rank_type", "daily")))

        task.theme = cls.normalize_optional_choice(data.get("theme", cls.FOLLOW_GLOBAL))
        task.rand = cls.normalize_optional_int(data.get("rand", 0), 1, 100)
        task.rank_trend_enabled = cls.normalize_tri_state_bool(
            data.get("rank_trend_enabled", cls.FOLLOW_GLOBAL)
        )
        task.rank_trend_days = cls.normalize_optional_int(data.get("rank_trend_days", 0), 2, 30)
        task.count_emoji_reactions = cls.normalize_tri_state_bool(
            data.get("count_emoji_reactions", cls.FOLLOW_GLOBAL)
        )
        task.title_style = cls.normalize_optional_choice(data.get("title_style", cls.FOLLOW_GLOBAL))
        task.custom_prompt = str(data.get("custom_prompt", "") or "")
        task.llm_refresh_period = cls.normalize_optional_choice(
            data.get("llm_refresh_period", cls.FOLLOW_GLOBAL)
        )
        task.llm_title_top_n = cls.normalize_optional_int(
            data.get("llm_title_top_n", 0), 1, 100
        )
        return task

    @staticmethod
    def normalize_rank_type(rank_type: Any) -> str:
        rank_type_str = str(rank_type).strip().lower()
        mapping = {
            "今日榜": "daily",
            "日榜": "daily",
            "今天": "daily",
            "总榜": "total",
            "本周榜": "weekly",
            "周榜": "weekly",
            "本月榜": "monthly",
            "月榜": "monthly",
            "本年榜": "yearly",
            "年榜": "yearly",
            "去年榜": "lastyear",
            "去年": "lastyear",
            "昨日榜": "yesterday",
            "昨日": "yesterday",
            "昨天": "yesterday",
            "week": "weekly",
            "month": "monthly",
            "year": "yearly",
            "last_year": "lastyear"
        }
        return mapping.get(rank_type_str, rank_type_str)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "__template_key": self.__template_key,
            "rule_name": self.rule_name,
            "enabled": self.enabled,
            "apply_to_all_groups": self.apply_to_all_groups,
            "target_groups": self.target_groups,
            "push_enabled": self.push_enabled,
            "push_time": self.push_time,
            "rank_type": self.rank_type,
            "theme": self.theme,
            "rand": self.rand,
            "rank_trend_enabled": self.rank_trend_enabled,
            "rank_trend_days": self.rank_trend_days,
            "count_emoji_reactions": self.count_emoji_reactions,
            "title_style": self.title_style,
            "custom_prompt": self.custom_prompt,
            "llm_refresh_period": self.llm_refresh_period,
            "llm_title_top_n": self.llm_title_top_n,
        }


@dataclass
class GroupTitleStyleConfig:
    """按群单独设置的头衔风格规则（对应 Web 面板 template_list 单项）。"""

    __template_key: str = "group_style"
    enabled: bool = True
    target_groups: List[str] = field(default_factory=list)
    title_style: str = "abstract"
    custom_prompt: str = ""

    @staticmethod
    def extract_group_match_keys(raw_group: Any) -> set:
        """提取可用于跨格式比对群组的候选标识集合（兼容纯群号、UMO 及隔离会话格式）。"""
        text = str(raw_group or "").strip()
        if not text:
            return set()
        keys = {text}
        if ":" in text:
            tail = text.rsplit(":", 1)[-1].strip()
            if tail:
                keys.add(tail)
                if "_" in tail:
                    sub = tail.rsplit("_", 1)[-1].strip()
                    if sub:
                        keys.add(sub)
        return keys

    def matches_group(self, group_id: Any, unified_msg_origin: Any = "") -> bool:
        """判断当前规则是否启用且匹配指定群组。"""
        if not self.enabled or not self.target_groups:
            return False
        query_keys = self.extract_group_match_keys(group_id) | self.extract_group_match_keys(
            unified_msg_origin
        )
        if not query_keys:
            return False
        for target in self.target_groups:
            if query_keys & self.extract_group_match_keys(target):
                return True
        return False

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'GroupTitleStyleConfig':
        rule = cls()
        if not isinstance(data, dict):
            return rule
        rule.__template_key = str(data.get("__template_key", "group_style") or "group_style")
        rule.enabled = bool(data.get("enabled", True))
        groups = data.get("target_groups", data.get("group_ids", []))
        if isinstance(groups, (str, int)):
            groups = [str(groups)]
        rule.target_groups = TimerTaskConfig.dedupe_groups(groups)
        rule.title_style = str(data.get("title_style", "abstract") or "abstract").strip() or "abstract"
        rule.custom_prompt = str(data.get("custom_prompt", "") or "")
        return rule

    def to_dict(self) -> Dict[str, Any]:
        return {
            "__template_key": self.__template_key,
            "enabled": self.enabled,
            "target_groups": self.target_groups,
            "title_style": self.title_style,
            "custom_prompt": self.custom_prompt,
        }


@dataclass
class MessageDate:
    """消息日期记录
    
    用于记录消息的日期信息，支持与标准date对象的相互转换。
    提供完整的比较和格式化功能。
    
    Attributes:
        year (int): 年份
        month (int): 月份
        day (int): 日期
        
    Methods:
        to_date(): 转换为标准date对象
        to_datetime(): 转换为标准datetime对象
        from_date(): 从date对象创建实例
        from_datetime(): 从datetime对象创建实例
        
    Example:
        >>> msg_date = MessageDate(2024, 1, 15)
        >>> print(msg_date.to_date())
        datetime.date(2024, 1, 15)
    """
    year: int
    month: int
    day: int
    
    def to_date(self) -> date:
        """转换为date对象
        
        将MessageDate实例转换为Python标准库中的date对象。
        
        Returns:
            date: 标准date对象，年月日信息相同
            
        Example:
            >>> msg_date = MessageDate(2024, 1, 15)
            >>> date_obj = msg_date.to_date()
            >>> print(type(date_obj))
            <class 'datetime.date'>
        """
        return date(self.year, self.month, self.day)
    
    def to_datetime(self) -> datetime:
        """转换为datetime对象
        
        将MessageDate实例转换为Python标准库中的datetime对象。
        时间部分将设置为00:00:00。
        
        Returns:
            datetime: 标准datetime对象，时间部分为00:00:00
            
        Example:
            >>> msg_date = MessageDate(2024, 1, 15)
            >>> dt = msg_date.to_datetime()
            >>> print(dt.time())
            00:00:00
        """
        return datetime.combine(self.to_date(), datetime.min.time())
    
    @classmethod
    def from_date(cls, date_obj: date):
        """从date对象创建
        
        从Python标准库中的date对象创建MessageDate实例。
        
        Args:
            date_obj (date): 标准date对象
            
        Returns:
            MessageDate: 对应的MessageDate实例
            
        Example:
            >>> from datetime import date
            >>> d = date(2024, 1, 15)
            >>> msg_date = MessageDate.from_date(d)
            >>> print(msg_date.year)
            2024
        """
        return cls(date_obj.year, date_obj.month, date_obj.day)
    
    @classmethod
    def from_datetime(cls, datetime_obj: datetime):
        """从datetime对象创建
        
        从Python标准库中的datetime对象创建MessageDate实例。
        只使用日期部分，忽略时间部分。
        
        Args:
            datetime_obj (datetime): 标准datetime对象
            
        Returns:
            MessageDate: 对应的MessageDate实例
            
        Example:
            >>> from datetime import datetime
            >>> dt = datetime(2024, 1, 15, 14, 30, 0)
            >>> msg_date = MessageDate.from_datetime(dt)
            >>> print(msg_date)
            2024-01-15
        """
        return cls.from_date(datetime_obj.date())
    
    def __str__(self) -> str:
        return f"{self.year}-{self.month:02d}-{self.day:02d}"
    
    def __eq__(self, other) -> bool:
        if not isinstance(other, MessageDate):
            return NotImplemented
        return (self.year == other.year and 
                self.month == other.month and 
                self.day == other.day)
    
    def __lt__(self, other) -> bool:
        if not isinstance(other, MessageDate):
            return NotImplemented
        return (self.year, self.month, self.day) < (other.year, other.month, other.day)


@dataclass
class UserData:
    """用户数据
    
    存储用户在群组中的发言统计数据，包括用户信息、发言总数和历史记录。
    支持数据序列化和反序列化，便于JSON存储。
    
    Attributes:
        user_id (str): 用户唯一标识符
        nickname (str): 用户昵称
        message_count (int): 总发言次数，默认为0
        history (List[MessageDate]): 发言日期历史记录列表
        last_date (Optional[str]): 最后发言日期的字符串表示
        first_message_time (Optional[int]): 首次发言时间戳
        last_message_time (Optional[int]): 最后发言时间戳
        
    Methods:
        add_message(): 添加新的消息记录
        get_last_message_date(): 获取最后发言日期
        get_message_count_in_period(): 获取指定时间段内的发言数量
        to_dict(): 转换为字典格式
        from_dict(): 从字典创建实例
        
    Example:
        >>> user = UserData("123456", "用户昵称")
        >>> user.add_message(MessageDate(2024, 1, 15))
        >>> print(user.message_count)
        1
    """
    user_id: str
    nickname: str
    message_count: int = 0
    sticker_count: int = 0
    history: List[MessageDate] = field(default_factory=list)
    last_date: Optional[str] = None
    first_message_time: Optional[int] = None
    last_message_time: Optional[int] = None
    avatar_url: Optional[str] = None
    # 按天聚合的字典 {date_str: count}，替代 history 列表存储
    # 10万条消息最多365个键值对，内存占用从O(n)降到O(365)
    _message_dates: Dict[str, int] = field(default_factory=dict)
    # 按天聚合的贴图计数 {date_str: count}
    _sticker_dates: Dict[str, int] = field(default_factory=dict)
    # LLM 生成的头衔文本（持久化到文件，重启后依然保留）
    llm_title: Optional[str] = None
    # LLM 生成的头衔颜色（持久化到文件），如 "#EF4444"
    llm_title_color: Optional[str] = None
    # LLM 生成头衔时的用户发言数（持久化到文件），用于增量更新判断
    llm_title_message_count: int = 0
    # LLM 生成头衔时对应的风格签名（持久化到文件），切换风格后自动刷新头衔
    llm_title_style: Optional[str] = None
    # LLM 最近一次生成头衔的日期字符串 YYYY-MM-DD（持久化到文件），用于按天/周/月周期刷新判断
    llm_title_updated_date: Optional[str] = None
    # display_title / display_title_color 为运行时属性，从 llm_title / llm_title_color 映射而来
    # 兼容旧代码逻辑，用于图片生成等场景
    display_title: Optional[str] = None
    display_title_color: Optional[str] = None
    # 时间段内的发言数（运行时属性，仅用于图片生成，不会持久化到文件）
    display_total: Optional[int] = None
    # 排行榜趋势标签（运行时属性，仅用于文字/图片展示，不会持久化到文件）
    display_trend_label: Optional[str] = None
    display_trend_type: Optional[str] = None



    
    def add_message(self, message_date: MessageDate, is_sticker: bool = False):
        """添加消息记录
        
        增加用户的发言计数并记录发言日期。使用按天聚合的字典存储，
        避免 history 列表无限增长导致内存泄漏。
        
        Args:
            message_date (MessageDate): 消息日期对象
            is_sticker (bool): 是否为表情包/贴图消息，默认 False
            
        Returns:
            None: 无返回值，直接修改对象状态
        """
        self.message_count += 1
        
        # 使用按天聚合的字典存储，每天只存一个 {date_str: count}
        # 10万条消息最多365个键值对，内存占用从O(n)降到O(365)
        date_str = str(message_date)
        if date_str not in self._message_dates:
            self._message_dates[date_str] = 0
        self._message_dates[date_str] += 1
        
        # 如果是贴图消息，更新贴图计数
        if is_sticker:
            self.sticker_count += 1
            if date_str not in self._sticker_dates:
                self._sticker_dates[date_str] = 0
            self._sticker_dates[date_str] += 1
        
        # 更新最后发言日期
        self.last_date = date_str
    
    def get_last_message_date(self) -> Optional[MessageDate]:
        """获取最后消息日期
        
        返回用户最后一次发言的日期，如果无发言记录则返回None。
        
        Returns:
            Optional[MessageDate]: 最后发言日期，如果无记录则返回None
        """
        if not self._message_dates:
            return None
        # 取最后一条记录的日期
        last_date_str = max(self._message_dates.keys())
        year, month, day = map(int, last_date_str.split('-'))
        return MessageDate(year, month, day)
    
    def _ensure_message_dates(self):
        """确保 _message_dates 数据完整
        
        兜底保护：如果 _message_dates 为空但 message_count > 0，
        说明数据可能有问题，尝试从 history 列表重建。
        这通常只会在旧数据升级后第一次加载时触发。
        """
        if not self._message_dates and self.message_count > 0 and self.history:
            try:
                for h in self.history:
                    date_str = str(h)
                    self._message_dates[date_str] = self._message_dates.get(date_str, 0) + 1
            except Exception:
                pass  # 重建失败不影响主功能
    
    def get_message_count_in_period(self, start_date: date, end_date: date) -> int:
        """获取指定时间段内的消息数量
        
        使用按天聚合的字典 O(1) 查询，比遍历 history 列表 O(n) 快得多。
        内置兜底保护：如果字典为空但 message_count > 0，自动从 history 重建。
        
        Args:
            start_date (date): 开始日期（包含）
            end_date (date): 结束日期（包含）
            
        Returns:
            int: 指定时间段内的发言次数
        """
        # 兜底保护：确保 _message_dates 数据完整
        self._ensure_message_dates()
        
        count = 0
        start_str = str(start_date)
        end_str = str(end_date)
        for date_str, day_count in self._message_dates.items():
            if start_str <= date_str <= end_str:
                count += day_count
        return count
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典
        
        将UserData实例转换为字典格式，便于JSON序列化。
        使用按天聚合的字典存储，大幅减少JSON文件体积。
        包含持久化的头衔字段（llm_title, llm_title_color）。
        
        Returns:
            Dict[str, Any]: 包含用户数据的字典
        """
        result = {
            "user_id": self.user_id,
            "nickname": self.nickname,
            "message_count": self.message_count,
            "history": [f"{date_str}:{count}" for date_str, count in sorted(self._message_dates.items())],
            "last_date": self.last_date,
            "first_message_time": self.first_message_time,
            "last_message_time": self.last_message_time
        }
        if self.avatar_url:
            result["avatar_url"] = self.avatar_url
        # 持久化贴图计数
        if self.sticker_count > 0:
            result["sticker_count"] = self.sticker_count
        if self._sticker_dates:
            result["sticker_dates"] = {k: v for k, v in sorted(self._sticker_dates.items())}
        # 持久化头衔字段
        if self.llm_title:
            result["llm_title"] = self.llm_title
        if self.llm_title_color:
            result["llm_title_color"] = self.llm_title_color
        # 持久化头衔生成时的发言数（用于增量更新）
        if self.llm_title_message_count > 0:
            result["llm_title_message_count"] = self.llm_title_message_count
        if self.llm_title_style:
            result["llm_title_style"] = self.llm_title_style
        if self.llm_title_updated_date:
            result["llm_title_updated_date"] = self.llm_title_updated_date
        return result

    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'UserData':
        """从字典创建
        
        从字典数据创建UserData实例，自动重建发言历史记录。
        兼容新旧两种格式：
        - 新格式: ["2024-01-15:3", "2024-01-16:5"] (按天聚合)
        - 旧格式: ["2024-01-15", "2024-01-15", "2024-01-15"] (逐条记录)
        
        Args:
            data (Dict[str, Any]): 用户数据字典
            
        Returns:
            UserData: 对应的UserData实例
        """
        user_data = cls(
            user_id=data["user_id"],
            nickname=data["nickname"],
            message_count=data.get("message_count", 0),
            last_date=data.get("last_date"),
            first_message_time=data.get("first_message_time"),
            last_message_time=data.get("last_message_time"),
            avatar_url=data.get("avatar_url")
        )
        
        # 重建 _message_dates（兼容新旧格式）
        if "history" in data:
            try:
                for hist_str in data["history"]:
                    try:
                        # 新格式: "2024-01-15:3"
                        if ':' in hist_str:
                            date_part, count_part = hist_str.rsplit(':', 1)
                            year, month, day = map(int, date_part.split('-'))
                            count = int(count_part)
                            user_data._message_dates[date_part] = count
                        else:
                            # 旧格式: "2024-01-15" (逐条)
                            year, month, day = map(int, hist_str.split('-'))
                            date_str = hist_str
                            if date_str not in user_data._message_dates:
                                user_data._message_dates[date_str] = 0
                            user_data._message_dates[date_str] += 1
                    except (ValueError, IndexError) as e:
                        logger.warning(f"跳过格式错误的日期记录 '{hist_str}': {e}")
                        continue
            except TypeError as e:
                logger.warning(f"history字段类型错误: {type(data.get('history'))}, 错误: {e}")
        
        # 恢复持久化的贴图计数
        if "sticker_count" in data:
            user_data.sticker_count = data["sticker_count"]
        if "sticker_dates" in data and isinstance(data["sticker_dates"], dict):
            user_data._sticker_dates = {k: int(v) for k, v in data["sticker_dates"].items()}
        # 恢复持久化的头衔字段
        if "llm_title" in data:
            user_data.llm_title = data["llm_title"]
        if "llm_title_color" in data:
            user_data.llm_title_color = data["llm_title_color"]
        # 恢复头衔生成时的发言数（用于增量更新）
        if "llm_title_message_count" in data:
            user_data.llm_title_message_count = data["llm_title_message_count"]
        if "llm_title_style" in data:
            user_data.llm_title_style = data["llm_title_style"]
        if "llm_title_updated_date" in data:
            user_data.llm_title_updated_date = data["llm_title_updated_date"]

        return user_data

    
    def __lt__(self, other) -> bool:
        """按总消息数排序"""
        if not isinstance(other, UserData):
            return NotImplemented
        return self.message_count < other.message_count  # 升序排列，用于sorted()函数


class PluginConfig:
    """插件基本配置
    
    存储插件的基本配置参数，包括显示设置、权限控制和日志管理。
    支持数据序列化和反序列化，便于配置文件的读写。
    
    Attributes:
        theme (str): 排行榜主题风格，支持手绘卡通、液态玻璃和下雪主题的深浅色版本
        auto_theme_switch (bool): 是否根据时间自动切换主题
        theme_switch_times (dict): 自动切换主题的时间配置，如 {"light": "06:00", "dark": "18:00"}
        is_admin_restricted (int): 是否限制管理员操作，0为不限制，1为限制
        rand (int): 排行榜显示人数，默认为20人
        if_send_pic (int): 是否发送图片，0为文字模式，1为图片模式（与Web Schema一致）
        detailed_logging_enabled (bool): 是否开启详细日志记录，关闭后隐藏"记录消息统计"等详细日志
        timer_enabled (bool): 是否启用定时推送功能
        timer_push_time (str): 定时推送时间（支持HH:MM或cron格式，如"09:00"或"0 9 * * *"）
        timer_target_groups (List[str]): 定时推送目标群组ID列表
        timer_rank_type (str): 定时推送的排行榜类型
        
    Methods:
        to_dict(): 转换为字典格式
        from_dict(): 从字典创建实例
        
    Example:
        >>> config = PluginConfig()
        >>> config.rand = 15
        >>> config.detailed_logging_enabled = False  # 隐藏详细日志
    """
    def __init__(self):
        self.theme = "default"  # 默认使用经典默认模板
        self.font_path = ""  # 自定义图片字体路径
        self.auto_theme_switch = False  # 是否根据时间自动切换主题
        self.theme_switch_times = {"light": "06:00", "dark": "18:00"}  # 浅色/深色主题切换时间
        self.is_admin_restricted = 0
        self.rand = 20
        self.rank_trend_enabled = True
        self.rank_trend_days = 7
        self.if_send_pic = 1
        self.render_mode = "playwright"  # 渲染方式: playwright / t2i / text
        self.detailed_logging_enabled = True  # 默认开启详细日志，便于调试
        self.count_emoji_reactions = False  # 默认不将贴表情回应计入发言次数
        
        # 定时功能配置
        self.timer_tasks: List[TimerTaskConfig] = []
        self.timer_enabled = False
        self.timer_push_time = "09:00"
        self.timer_target_groups = []
        self.timer_rank_type = "daily"  # 默认推送今日排行榜
        
        # 屏蔽用户列表
        self.blocked_users = []
        
        # 屏蔽群聊列表
        self.blocked_groups = []
        
        # 发言里程碑推送配置
        self.milestone_enabled = False
        self.milestone_targets = [666, 1000, 2333, 5000, 6666, 10000, 23333]
        
        # LLM 头衔分析配置
        self.llm_enabled = False
        self.llm_provider_id = ""
        self.llm_title_style = "default"
        self.llm_group_title_styles: List[GroupTitleStyleConfig] = []
        # 提示词默认空，由 LLMAnalyzer 的预设风格提示词兜底
        self.llm_system_prompt = ""
        self.llm_max_retries = 2
        self.llm_min_daily_messages = 0
        self.llm_refresh_period = "daily"
        # 仅前 N 名生成/刷新头衔（0 = 不额外限制，跟随排行榜显示人数 rand）
        self.llm_title_top_n = 0
        self.llm_cache_message_content = False
        self.llm_max_cached_messages = 30
        self.llm_enable_on_manual = False
        self.llm_sync_qq_title = False
        # 下发/恢复 QQ 群专属头衔间隔秒数（防风控，默认 3 秒，实际附带随机抖动）
        self.llm_sync_qq_title_interval = 3
        # 头衔生成黑名单（支持纯用户ID全局屏蔽，或 群号:用户ID 单群屏蔽；不影响正常发言统计与排行）
        self.llm_title_blocked_users: List[str] = []
        # Telegram Bot Token（用于获取TG用户头像）
        self.tg_bot_token = ""
        
        # Discord Bot Token（用于获取Discord用户头像）
        self.dc_bot_token = ""
        
        # 提示词版本号，版本升级时自动覆写
        self.llm_prompt_version = ""

    def get_primary_timer_task(self) -> TimerTaskConfig:
        enabled_push_tasks = [
            task for task in self.timer_tasks if task.enabled and getattr(task, "push_enabled", True)
        ]
        if enabled_push_tasks:
            return enabled_push_tasks[0]
        push_tasks = [
            task
            for task in self.timer_tasks
            if getattr(task, "push_enabled", True)
            or getattr(task, "template_key", getattr(task, "__template_key", "rank_push"))
            in ("rank_push", "all_groups_rule")
        ]
        if push_tasks:
            return push_tasks[0]
        task = TimerTaskConfig.from_dict(
            {
                "__template_key": "rank_push",
                "enabled": self.timer_enabled,
                "push_enabled": True,
                "push_time": self.timer_push_time,
                "target_groups": list(self.timer_target_groups),
                "rank_type": TimerTaskConfig.normalize_rank_type(self.timer_rank_type),
            }
        )
        self.timer_tasks.append(task)
        return task

    def sync_primary_timer_task(self):
        task = self.get_primary_timer_task()
        task.enabled = self.timer_enabled
        task.push_enabled = True
        task.push_time = self.timer_push_time
        task.target_groups = TimerTaskConfig.dedupe_groups(self.timer_target_groups)
        task.rank_type = TimerTaskConfig.normalize_rank_type(self.timer_rank_type)
        enabled_push_tasks = [
            timer_task
            for timer_task in self.timer_tasks
            if timer_task.enabled and getattr(timer_task, "push_enabled", True)
        ]
        self.timer_enabled = bool(enabled_push_tasks)
        primary_task = enabled_push_tasks[0] if enabled_push_tasks else task
        self.timer_push_time = primary_task.push_time
        self.timer_target_groups = primary_task.target_groups
        self.timer_rank_type = primary_task.rank_type

    def to_dict(self) -> Dict[str, Any]:
        """转换为字典
        
        将PluginConfig实例转换为字典格式，便于JSON序列化。
        与Web Schema保持一致的字段名，确保配置能够正确加载。
        
        Returns:
            Dict[str, Any]: 包含所有配置数据的字典，包括：
                - is_admin_restricted: 管理员限制设置
                - rand: 排行榜显示人数
                - if_send_pic: 图片模式设置（与Schema一致）
                - timer_enabled: 定时功能开关
                - timer_push_time: 定时推送时间
                - timer_target_groups: 定时推送群组
                - timer_rank_type: 定时推送排行榜类型
                
        Example:
            >>> config = PluginConfig()
            >>> data = config.to_dict()
            >>> print(data['rand'])
            20
        """
        return {
            "theme": self.theme,
            "font_path": self.font_path,
            "auto_theme_switch": self.auto_theme_switch,
            "theme_switch_light_time": self.theme_switch_times.get("light", "06:00"),
            "theme_switch_dark_time": self.theme_switch_times.get("dark", "18:00"),
            "is_admin_restricted": self.is_admin_restricted,
            "rand": self.rand,
            "rank_trend_enabled": self.rank_trend_enabled,
            "rank_trend_days": self.rank_trend_days,
            "if_send_pic": self.if_send_pic,
            "detailed_logging_enabled": self.detailed_logging_enabled,
            "count_emoji_reactions": self.count_emoji_reactions,
            "timer_tasks": [task.to_dict() for task in self.timer_tasks],
            "timer_enabled": self.timer_enabled,
            "timer_push_time": self.timer_push_time,
            "timer_target_groups": self.timer_target_groups,
            "timer_rank_type": self.timer_rank_type,
            "blocked_users": self.blocked_users,
            "blocked_groups": self.blocked_groups,
            "milestone_enabled": self.milestone_enabled,
            "milestone_targets": self.milestone_targets,
            "llm_enabled": self.llm_enabled,
            "llm_provider_id": self.llm_provider_id,
            "llm_title_style": self.llm_title_style,
            "llm_group_title_styles": [rule.to_dict() for rule in self.llm_group_title_styles],
            "llm_system_prompt": self.llm_system_prompt,
            "llm_max_retries": self.llm_max_retries,
            "llm_min_daily_messages": self.llm_min_daily_messages,
            "llm_refresh_period": self.llm_refresh_period,
            "llm_title_top_n": self.llm_title_top_n,
            "llm_cache_message_content": self.llm_cache_message_content,
            "llm_max_cached_messages": self.llm_max_cached_messages,
            "llm_enable_on_manual": self.llm_enable_on_manual,
            "llm_sync_qq_title": self.llm_sync_qq_title,
            "llm_sync_qq_title_interval": self.llm_sync_qq_title_interval,
            "llm_title_blocked_users": list(self.llm_title_blocked_users),
            "llm_prompt_version": self.llm_prompt_version,
            "tg_bot_token": self.tg_bot_token,
            "dc_bot_token": self.dc_bot_token
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'PluginConfig':
        """从字典创建基本配置
        
        从字典数据创建PluginConfig实例，使用默认值填充缺失字段。
        支持字段名映射，兼容旧版本配置格式。
        
        Args:
            data (Dict[str, Any]): 配置数据字典，可能包含：
                - is_admin_restricted: 管理员限制设置
                - rand: 排行榜显示人数
                - if_send_pic: 图片模式设置（标准字段）
                - send_pic: 图片模式设置（旧版本字段，兼容）
                - timer_enabled: 定时功能开关
                - timer_push_time: 定时推送时间
                - timer_target_groups: 定时推送群组
                - timer_rank_type: 定时推送排行榜类型
            
        Returns:
            PluginConfig: 对应的PluginConfig实例
            
        Example:
            >>> data = {"rand": 15, "if_send_pic": 0}
            >>> config = PluginConfig.from_dict(data)
            >>> print(config.rand)
            15
        """
        # 创建默认实例
        config = cls()
        
        # 支持字段名映射 - if_send_pic是标准字段，send_pic是兼容字段
        if_send_pic_raw = data.get("if_send_pic", data.get("send_pic", "图片"))
        # 兼容新旧配置：字符串 "图片"/"文字" 或 int 1/0
        if isinstance(if_send_pic_raw, str):
            if_send_pic = 0 if if_send_pic_raw == "文字" else 1
        else:
            if_send_pic = int(if_send_pic_raw)
        
        # 设置配置值
        config.theme = data.get("theme", "default")
        config.font_path = str(data.get("font_path", "") or "").strip()
        config.auto_theme_switch = data.get("auto_theme_switch", False)
        
        # 兼容处理：从 theme_switch_times 字典或独立的 theme_switch_light_time/theme_switch_dark_time 字段读取
        light_time = data.get("theme_switch_light_time", "")
        dark_time = data.get("theme_switch_dark_time", "")
        theme_times = data.get("theme_switch_times", {})
        if isinstance(theme_times, dict):
            light_time = theme_times.get("light") or light_time
            dark_time = theme_times.get("dark") or dark_time
        config.theme_switch_times = {
            "light": light_time if light_time else "06:00",
            "dark": dark_time if dark_time else "18:00"
        }
        config.is_admin_restricted = data.get("is_admin_restricted", 0)
        config.rand = data.get("rand", 20)
        config.rank_trend_enabled = bool(data.get("rank_trend_enabled", True))
        try:
            config.rank_trend_days = max(2, min(30, int(data.get("rank_trend_days", 7))))
        except (TypeError, ValueError):
            config.rank_trend_days = 7
        config.if_send_pic = if_send_pic
        config.render_mode = str(data.get("render_mode", config.render_mode))
        config.detailed_logging_enabled = data.get("detailed_logging_enabled", True)
        config.count_emoji_reactions = bool(data.get("count_emoji_reactions", False))
        timer_tasks_raw = data.get("timer_tasks", [])
        if isinstance(timer_tasks_raw, list):
            config.timer_tasks = [TimerTaskConfig.from_dict(task) for task in timer_tasks_raw if isinstance(task, dict)]

        legacy_timer_enabled = data.get("timer_enabled", False)
        legacy_target_groups = data.get("timer_target_groups", [])
        if not config.timer_tasks and (legacy_timer_enabled or legacy_target_groups):
            config.timer_tasks = [TimerTaskConfig.from_dict({
                "__template_key": "rank_push",
                "enabled": legacy_timer_enabled,
                "push_time": data.get("timer_push_time", "09:00"),
                "target_groups": legacy_target_groups,
                "rank_type": TimerTaskConfig.normalize_rank_type(data.get("timer_rank_type", "daily"))
            })]

        enabled_push_tasks = [
            task for task in config.timer_tasks if task.enabled and getattr(task, "push_enabled", True)
        ]
        any_push_tasks = [
            task for task in config.timer_tasks if getattr(task, "push_enabled", True)
        ]
        primary_task = (
            enabled_push_tasks[0]
            if enabled_push_tasks
            else (any_push_tasks[0] if any_push_tasks else None)
        )
        config.timer_enabled = bool(enabled_push_tasks)
        if primary_task:
            config.timer_push_time = primary_task.push_time
            config.timer_target_groups = TimerTaskConfig.dedupe_groups(primary_task.target_groups)
            config.timer_rank_type = primary_task.rank_type
        else:
            config.timer_push_time = data.get("timer_push_time", "09:00")
            config.timer_target_groups = TimerTaskConfig.dedupe_groups(data.get("timer_target_groups", []))
            config.timer_rank_type = TimerTaskConfig.normalize_rank_type(data.get("timer_rank_type", "daily"))
        config.blocked_users = data.get("blocked_users", [])
        config.blocked_groups = data.get("blocked_groups", [])
        config.milestone_enabled = data.get("milestone_enabled", False)
        config.milestone_targets = data.get("milestone_targets", [666, 1000, 2333, 5000, 6666, 10000, 23333])
        
        # LLM 头衔分析配置
        config.llm_enabled = data.get("llm_enabled", False)
        config.llm_provider_id = data.get("llm_provider_id", "")
        config.llm_title_style = str(data.get("llm_title_style", "default") or "default").strip() or "default"
        group_styles_raw = data.get("llm_group_title_styles", [])
        if isinstance(group_styles_raw, list):
            config.llm_group_title_styles = [
                GroupTitleStyleConfig.from_dict(item)
                for item in group_styles_raw
                if isinstance(item, dict)
            ]
        config.llm_system_prompt = data.get("llm_system_prompt", "")
        config.llm_max_retries = data.get("llm_max_retries", 2)
        config.llm_min_daily_messages = data.get("llm_min_daily_messages", 0)
        config.llm_refresh_period = str(data.get("llm_refresh_period", "daily") or "daily").strip() or "daily"
        try:
            raw_top_n = int(data.get("llm_title_top_n", 0) or 0)
            config.llm_title_top_n = max(0, min(100, raw_top_n))
        except (TypeError, ValueError):
            config.llm_title_top_n = 0
        config.llm_cache_message_content = bool(data.get("llm_cache_message_content", False))
        try:
            config.llm_max_cached_messages = max(5, min(100, int(data.get("llm_max_cached_messages", 30))))
        except (TypeError, ValueError):
            config.llm_max_cached_messages = 30
        config.llm_enable_on_manual = data.get("llm_enable_on_manual", False)
        config.llm_sync_qq_title = bool(data.get("llm_sync_qq_title", False))
        try:
            raw_interval = data.get("llm_sync_qq_title_interval", 3)
            if raw_interval is None or raw_interval == "":
                config.llm_sync_qq_title_interval = 3
            else:
                interval_val = float(raw_interval)
                interval_val = max(0.0, min(30.0, interval_val))
                config.llm_sync_qq_title_interval = (
                    int(interval_val) if interval_val.is_integer() else round(interval_val, 2)
                )
        except (TypeError, ValueError):
            config.llm_sync_qq_title_interval = 3
        raw_title_blocked = data.get("llm_title_blocked_users", [])
        if isinstance(raw_title_blocked, (str, int)):
            raw_title_blocked = [str(raw_title_blocked)]
        if isinstance(raw_title_blocked, list):
            config.llm_title_blocked_users = TimerTaskConfig.dedupe_groups(raw_title_blocked)
        config.llm_prompt_version = data.get("llm_prompt_version", "")
        
        # Token 配置（不持久化到磁盘，从 AstrBot 配置读取，已在初始化时通过 config 传入）
        config.tg_bot_token = data.get("tg_bot_token", "")
        config.dc_bot_token = data.get("dc_bot_token", "")
        
        return config

    @staticmethod
    def _apply_task_overrides(
        target_cfg: 'PluginConfig',
        task: TimerTaskConfig,
        global_prompt: str,
    ) -> None:
        """将单条群组规则中的非 follow_global 设置叠加到目标配置副本上。"""
        follow = TimerTaskConfig.FOLLOW_GLOBAL

        if task.theme and task.theme != follow:
            target_cfg.theme = task.theme

        if isinstance(task.rand, int) and task.rand > 0:
            target_cfg.rand = max(1, min(100, int(task.rand)))

        if task.rank_trend_enabled in ("true", "false"):
            target_cfg.rank_trend_enabled = task.rank_trend_enabled == "true"

        if isinstance(task.rank_trend_days, int) and task.rank_trend_days > 0:
            target_cfg.rank_trend_days = max(2, min(30, int(task.rank_trend_days)))

        if task.count_emoji_reactions in ("true", "false"):
            target_cfg.count_emoji_reactions = task.count_emoji_reactions == "true"

        if task.title_style and task.title_style != follow:
            raw_style = str(task.title_style).strip()
            if raw_style.lower() in {"custom", "自定义", "自定义提示词"}:
                target_cfg.llm_title_style = "custom"
                target_cfg.llm_system_prompt = task.custom_prompt.strip() or global_prompt
            else:
                target_cfg.llm_title_style = raw_style or "default"
                target_cfg.llm_system_prompt = ""

        if task.llm_refresh_period and task.llm_refresh_period != follow:
            period_map = {
                "daily": "daily",
                "天": "daily",
                "每日": "daily",
                "按天": "daily",
                "weekly": "weekly",
                "week": "weekly",
                "周": "weekly",
                "星期": "weekly",
                "每周": "weekly",
                "按星期": "weekly",
                "monthly": "monthly",
                "month": "monthly",
                "月": "monthly",
                "每月": "monthly",
                "按月": "monthly",
                "increment": "increment",
                "增量": "increment",
                "按增量": "increment",
            }
            raw_period = str(task.llm_refresh_period).strip()
            target_cfg.llm_refresh_period = period_map.get(
                raw_period.lower(), period_map.get(raw_period, raw_period)
            )

        if isinstance(task.llm_title_top_n, int) and task.llm_title_top_n > 0:
            target_cfg.llm_title_top_n = max(1, min(100, int(task.llm_title_top_n)))

    def _iter_ordered_matching_tasks(
        self,
        group_id: Any,
        unified_msg_origin: Any = "",
    ) -> List[Tuple[str, TimerTaskConfig]]:
        """按优先级从低到高返回命中指定群组的启用规则：
        全部群规则 < 多群批量规则 < 单群独立规则（同级内后添加的规则覆盖先添加的规则）。
        """
        has_group_query = bool(
            str(group_id or "").strip() or str(unified_msg_origin or "").strip()
        )
        all_group_rules: List[Tuple[str, TimerTaskConfig]] = []
        multi_group_rules: List[Tuple[str, TimerTaskConfig]] = []
        single_group_rules: List[Tuple[str, TimerTaskConfig]] = []

        for task in self.timer_tasks:
            if not getattr(task, "enabled", False):
                continue
            if task.is_all_groups_rule():
                all_group_rules.append(("全部群规则设置", task))
            elif has_group_query and task.matches_group(group_id, unified_msg_origin):
                if len(task.target_groups) == 1:
                    single_group_rules.append(("本群独立设置", task))
                else:
                    multi_group_rules.append(("多群规则设置", task))

        return all_group_rules + multi_group_rules + single_group_rules

    def resolve_for_group(
        self,
        group_id: Any,
        unified_msg_origin: Any = "",
    ) -> 'PluginConfig':
        """解析指定群组的最终生效配置（按 全局默认 < 旧版兼容规则 < 全群规则 < 多群规则 < 单群规则 层叠覆盖）。"""
        resolved = copy.copy(self)
        global_prompt = getattr(self, "_root_llm_system_prompt", self.llm_system_prompt)
        setattr(resolved, "_root_llm_system_prompt", global_prompt)

        has_group_query = bool(
            str(group_id or "").strip() or str(unified_msg_origin or "").strip()
        )
        if has_group_query:
            for legacy_rule in self.llm_group_title_styles:
                if legacy_rule.matches_group(group_id, unified_msg_origin):
                    raw_style = str(legacy_rule.title_style or "").strip()
                    if raw_style.lower() in {"custom", "自定义", "自定义提示词"}:
                        resolved.llm_title_style = "custom"
                        resolved.llm_system_prompt = (
                            legacy_rule.custom_prompt.strip() or global_prompt
                        )
                    else:
                        resolved.llm_title_style = raw_style or "default"
                        resolved.llm_system_prompt = ""

        for _, task in self._iter_ordered_matching_tasks(group_id, unified_msg_origin):
            self._apply_task_overrides(resolved, task, global_prompt)

        return resolved

    def get_group_override_sources(
        self,
        group_id: Any,
        unified_msg_origin: Any = "",
    ) -> Dict[str, str]:
        """查询指定群组各解耦项的当前配置来源文案。"""
        follow = TimerTaskConfig.FOLLOW_GLOBAL
        sources = {
            "theme": "跟随全局默认",
            "rand": "跟随全局默认",
            "rank_trend_enabled": "跟随全局默认",
            "rank_trend_days": "跟随全局默认",
            "count_emoji_reactions": "跟随全局默认",
            "title_style": "跟随全局默认",
            "llm_refresh_period": "跟随全局默认",
            "llm_title_top_n": "跟随全局默认",
        }
        for legacy_rule in self.llm_group_title_styles:
            if legacy_rule.matches_group(group_id, unified_msg_origin):
                sources["title_style"] = (
                    "本群独立设置" if len(legacy_rule.target_groups) == 1 else "多群规则设置"
                )
        for label, task in self._iter_ordered_matching_tasks(group_id, unified_msg_origin):
            if task.theme and task.theme != follow:
                sources["theme"] = label
            if isinstance(task.rand, int) and task.rand > 0:
                sources["rand"] = label
            if task.rank_trend_enabled in ("true", "false"):
                sources["rank_trend_enabled"] = label
            if isinstance(task.rank_trend_days, int) and task.rank_trend_days > 0:
                sources["rank_trend_days"] = label
            if task.count_emoji_reactions in ("true", "false"):
                sources["count_emoji_reactions"] = label
            if task.title_style and task.title_style != follow:
                sources["title_style"] = label
            if task.llm_refresh_period and task.llm_refresh_period != follow:
                sources["llm_refresh_period"] = label
            if isinstance(task.llm_title_top_n, int) and task.llm_title_top_n > 0:
                sources["llm_title_top_n"] = label
        return sources

    def get_matching_group_title_style_rule(
        self,
        group_id: Any,
        unified_msg_origin: Any = "",
    ) -> Optional[Any]:
        """查找目标群组命中的最高优先级头衔风格规则（兼容统一 timer_tasks 与旧版 llm_group_title_styles）。"""
        follow = TimerTaskConfig.FOLLOW_GLOBAL
        for _, task in reversed(self._iter_ordered_matching_tasks(group_id, unified_msg_origin)):
            if task.title_style and task.title_style != follow:
                return task
        for rule in reversed(self.llm_group_title_styles):
            if rule.matches_group(group_id, unified_msg_origin):
                return rule
        return None

    def resolve_group_llm_prompt_config(
        self,
        group_id: Any,
        unified_msg_origin: Any = "",
    ) -> Tuple[str, str]:
        """解析指定群组应使用的 ``(title_style, system_prompt)`` 二元组。

        若该群命中了启用的独立规则则使用群独立配置；否则回退到全局默认配置。
        """
        resolved = self.resolve_for_group(group_id, unified_msg_origin)
        return resolved.llm_title_style, resolved.llm_system_prompt

    def upsert_group_rule(
        self,
        group_id: Any,
        unified_msg_origin: Any = "",
        **overrides: Any,
    ) -> Optional[TimerTaskConfig]:
        """在统一群组规则列表 ``timer_tasks`` 中为单个群创建、更新或清理独立解耦配置。

        不会破坏含多个群的定时推送任务卡片；若存在仅针对该群的规则卡片则原地更新，
        当纯独立设置卡片的所有解耦项均恢复为跟随全局时自动移除空卡片。
        """
        gid = str(group_id or "").strip()
        if not gid:
            return None

        follow = TimerTaskConfig.FOLLOW_GLOBAL
        match_keys = GroupTitleStyleConfig.extract_group_match_keys(
            gid
        ) | GroupTitleStyleConfig.extract_group_match_keys(unified_msg_origin)
        preferred_target = str(unified_msg_origin or "").strip() or gid

        # 若本次更新涉及 title_style，同步清理旧版 llm_group_title_styles 中该群的残留条目
        if "title_style" in overrides:
            cleaned_legacy: List[GroupTitleStyleConfig] = []
            for rule in self.llm_group_title_styles:
                remaining = [
                    t
                    for t in rule.target_groups
                    if not (match_keys & GroupTitleStyleConfig.extract_group_match_keys(t))
                ]
                if remaining:
                    rule.target_groups = remaining
                    cleaned_legacy.append(rule)
            self.llm_group_title_styles = cleaned_legacy

        # 若有非推送的多群纯覆盖规则包含该群，且本次正在将某字段重置回 follow_global / 0，先将该群从非推送多群覆盖卡片拆出（保留该卡片对其他群的设置）
        for field_name, raw_val in list(overrides.items()):
            is_reset = (
                raw_val is None
                or (field_name in {"rand", "rank_trend_days", "llm_title_top_n"} and int(raw_val or 0) <= 0)
                or (
                    field_name
                    in {
                        "theme",
                        "rank_trend_enabled",
                        "count_emoji_reactions",
                        "title_style",
                        "llm_refresh_period",
                    }
                    and TimerTaskConfig.normalize_optional_choice(raw_val) == follow
                )
            )
            if not is_reset:
                continue
            cleaned_tasks: List[TimerTaskConfig] = []
            for task in self.timer_tasks:
                if (
                    not getattr(task, "push_enabled", True)
                    and not task.is_all_groups_rule()
                    and len(task.target_groups) > 1
                    and task.matches_group(gid, unified_msg_origin)
                ):
                    remaining = [
                        t
                        for t in task.target_groups
                        if not (match_keys & GroupTitleStyleConfig.extract_group_match_keys(t))
                    ]
                    if remaining:
                        task.target_groups = remaining
                        cleaned_tasks.append(task)
                else:
                    cleaned_tasks.append(task)
            self.timer_tasks = cleaned_tasks

        # 查找现有的单群规则（优先匹配非推送的 group_override 单群卡片，其次单群 rank_push 卡片）
        target_task: Optional[TimerTaskConfig] = None
        for task in reversed(self.timer_tasks):
            if (
                task.enabled
                and not task.is_all_groups_rule()
                and len(task.target_groups) == 1
                and task.matches_group(gid, unified_msg_origin)
            ):
                target_task = task
                break

        created_new = False
        if target_task is None:
            target_task = TimerTaskConfig.from_dict(
                {
                    "__template_key": "group_override",
                    "enabled": True,
                    "apply_to_all_groups": False,
                    "target_groups": [preferred_target],
                    "push_enabled": False,
                }
            )
            created_new = True

        if "theme" in overrides:
            target_task.theme = TimerTaskConfig.normalize_optional_choice(overrides["theme"])
        if "rand" in overrides:
            target_task.rand = TimerTaskConfig.normalize_optional_int(overrides["rand"], 1, 100)
        if "rank_trend_enabled" in overrides:
            target_task.rank_trend_enabled = TimerTaskConfig.normalize_tri_state_bool(
                overrides["rank_trend_enabled"]
            )
        if "rank_trend_days" in overrides:
            target_task.rank_trend_days = TimerTaskConfig.normalize_optional_int(
                overrides["rank_trend_days"], 2, 30
            )
        if "count_emoji_reactions" in overrides:
            target_task.count_emoji_reactions = TimerTaskConfig.normalize_tri_state_bool(
                overrides["count_emoji_reactions"]
            )
        if "title_style" in overrides:
            target_task.title_style = TimerTaskConfig.normalize_optional_choice(
                overrides["title_style"]
            )
            if target_task.title_style != "custom":
                target_task.custom_prompt = ""
        if "custom_prompt" in overrides:
            target_task.custom_prompt = str(overrides["custom_prompt"] or "")
        if "llm_refresh_period" in overrides:
            target_task.llm_refresh_period = TimerTaskConfig.normalize_optional_choice(
                overrides["llm_refresh_period"]
            )
        if "llm_title_top_n" in overrides:
            target_task.llm_title_top_n = TimerTaskConfig.normalize_optional_int(
                overrides["llm_title_top_n"], 1, 100
            )

        if created_new:
            if target_task.has_custom_overrides():
                self.timer_tasks.append(target_task)
                return target_task
            return None

        # 如果已有单群卡片未开启定时推送，且所有解耦覆盖项都已恢复默认，自动清理该卡片
        if not target_task.push_enabled and not target_task.has_custom_overrides():
            self.timer_tasks = [t for t in self.timer_tasks if t is not target_task]
            return None

        return target_task

    @staticmethod
    def _split_scoped_title_block_entry(raw_entry: Any) -> Tuple[str, str]:
        """解析头衔黑名单单条配置，返回 ``(scope_group, user_id)``。

        - 纯用户 ID（如 ``"2842560832"``）返回 ``("", "2842560832")``，代表全群生效；
        - 带群作用域（如 ``"1081839722:2842560832"``、``"1081839722/2842560832"`` 或
          ``"Amy:GroupMessage:1081839722:2842560832"``）返回 ``(group_part, user_id)``。
        """
        text = str(raw_entry or "").strip()
        if not text:
            return "", ""
        for sep in ("/", "|"):
            if sep in text:
                grp, uid = text.rsplit(sep, 1)
                return grp.strip(), uid.strip()
        if ":" in text:
            grp, uid = text.rsplit(":", 1)
            return grp.strip(), uid.strip()
        return "", text

    def is_user_title_blocked(self, user_id: Any, group_id: Any = "") -> bool:
        """判断指定用户在目标群聊（或全局）是否处于头衔生成黑名单中。"""
        uid = str(user_id or "").strip()
        if not uid:
            return False
        for full_blocked in getattr(self, "blocked_users", []) or []:
            if str(full_blocked).strip() == uid:
                return True

        group_keys = GroupTitleStyleConfig.extract_group_match_keys(group_id)
        for entry in getattr(self, "llm_title_blocked_users", []) or []:
            scope_grp, target_uid = self._split_scoped_title_block_entry(entry)
            if target_uid != uid:
                continue
            if not scope_grp:
                return True
            if group_keys and (
                group_keys & GroupTitleStyleConfig.extract_group_match_keys(scope_grp)
            ):
                return True
        return False

    def get_title_blocked_user_ids_for_group(self, group_id: Any = "") -> set:
        """返回在指定群聊中所有不参与头衔生成与 QQ 专属头衔下发的用户 ID 集合。"""
        blocked: set = {
            str(u).strip()
            for u in (getattr(self, "blocked_users", []) or [])
            if str(u).strip()
        }
        group_keys = GroupTitleStyleConfig.extract_group_match_keys(group_id)
        for entry in getattr(self, "llm_title_blocked_users", []) or []:
            scope_grp, target_uid = self._split_scoped_title_block_entry(entry)
            if not target_uid:
                continue
            if not scope_grp:
                blocked.add(target_uid)
            elif group_keys and (
                group_keys & GroupTitleStyleConfig.extract_group_match_keys(scope_grp)
            ):
                blocked.add(target_uid)
        return blocked

    def add_title_blocked_user(self, user_id: Any, group_id: Any = "") -> bool:
        """将用户加入头衔生成黑名单（传入 ``group_id`` 为单群屏蔽，留空为全局屏蔽）。

        Returns:
            若新增了黑名单条目返回 ``True``，已在黑名单中则返回 ``False``。
        """
        uid = str(user_id or "").strip()
        if not uid:
            return False
        gid = str(group_id or "").strip()
        if ":" in gid:
            gid = gid.rsplit(":", 1)[-1].strip()

        if self.is_user_title_blocked(uid, gid):
            # 若此前仅单群屏蔽而本次要求升级为全局屏蔽，继续写入全局条目
            if gid or any(
                self._split_scoped_title_block_entry(e) == ("", uid)
                for e in self.llm_title_blocked_users
            ):
                return False

        token = f"{gid}:{uid}" if gid else uid
        if token not in self.llm_title_blocked_users:
            self.llm_title_blocked_users.append(token)
            return True
        return False

    def remove_title_blocked_user(
        self,
        user_id: Any,
        group_id: Any = "",
        *,
        remove_global: bool = True,
    ) -> bool:
        """将用户从头衔生成黑名单中移除。

        Args:
            user_id: 目标用户 ID。
            group_id: 当前群号（会移除匹配该群的 ``群号:用户ID`` 条目）。
            remove_global: 是否同时移除不带群号的全局 ``用户ID`` 条目。

        Returns:
            是否有任何条目被移除。
        """
        uid = str(user_id or "").strip()
        if not uid or not self.llm_title_blocked_users:
            return False
        group_keys = GroupTitleStyleConfig.extract_group_match_keys(group_id)
        kept: List[str] = []
        removed = False
        for entry in self.llm_title_blocked_users:
            scope_grp, target_uid = self._split_scoped_title_block_entry(entry)
            if target_uid != uid:
                kept.append(entry)
                continue
            if not scope_grp:
                if remove_global or not group_keys:
                    removed = True
                else:
                    kept.append(entry)
            elif not group_keys or (
                group_keys & GroupTitleStyleConfig.extract_group_match_keys(scope_grp)
            ):
                removed = True
            else:
                kept.append(entry)
        self.llm_title_blocked_users = kept
        return removed

    def set_group_title_style(
        self,
        group_id: Any,
        title_style: Optional[str],
        unified_msg_origin: Any = "",
    ) -> None:
        """为单个群组设置或清除独立头衔风格（写入统一群组规则列表并兼容旧调用）。"""
        self.upsert_group_rule(
            group_id,
            unified_msg_origin=unified_msg_origin,
            title_style=title_style if title_style is not None else TimerTaskConfig.FOLLOW_GLOBAL,
        )


@dataclass
class GroupInfo:
    """群组信息
    
    存储群组的基本信息，包括群ID、群名称和成员数量。
    用于排行榜显示和群组识别。
    
    Attributes:
        group_id (str): 群组唯一标识符
        group_name (str): 群组名称，默认为空字符串
        member_count (int): 群组成员数量，默认为0
        unified_msg_origin (str): 消息来源标识，格式 "平台名:消息类型:群ID"
                                  用于识别平台（qq/telegram/discord/lark等）
        
    Methods:
        to_dict(): 转换为字典格式
        
    Example:
        >>> group = GroupInfo("123456789", "测试群", 50)
        >>> print(group.group_name)
        '测试群'
    """
    group_id: str
    group_name: str = ""
    member_count: int = 0
    unified_msg_origin: str = ""
    
    def get_platform(self) -> str:
        """从 unified_msg_origin 中提取平台名
        
        格式: "平台名:消息类型:群ID"
        例如: "qq:GroupMessage:123456" -> "qq"
              "Amydd:GroupMessage:-100123" -> "Amydd" (Telegram)  
              "discord:..." -> "discord"
              "lark:..." -> "lark" (飞书)
        
        Returns:
            str: 平台名，无法识别时返回 ""
        """
        if self.unified_msg_origin and ':' in self.unified_msg_origin:
            return self.unified_msg_origin.split(':', 1)[0]
        return ""
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典
        
        将GroupInfo实例转换为字典格式，便于JSON序列化。
        
        Returns:
            Dict[str, Any]: 包含群组信息的字典，包括：
                - group_id: 群组ID
                - group_name: 群组名称
                - member_count: 成员数量
                
        Example:
            >>> group = GroupInfo("123", "测试群")
            >>> data = group.to_dict()
            >>> print(data['group_name'])
            '测试群'
        """
        return {
            "group_id": self.group_id,
            "group_name": self.group_name,
            "member_count": self.member_count
        }


@dataclass
class RankData:
    """排行榜数据
    
    存储完整的排行榜信息，包括群组信息、标题、用户数据和统计信息。
    用于排行榜的生成和显示。
    
    Attributes:
        group_info (GroupInfo): 群组信息对象
        title (str): 排行榜标题
        users (List[UserData]): 用户数据列表
        total_messages (int): 总消息数
        generated_at (datetime): 生成时间，默认为当前时间
        
    Methods:
        to_dict(): 转换为字典格式
        
    Example:
        >>> group_info = GroupInfo("123", "测试群")
        >>> rank_data = RankData(group_info, "排行榜", [], 100)
        >>> print(rank_data.title)
        '排行榜'
    """
    group_info: GroupInfo
    title: str
    users: List[UserData]
    total_messages: int
    generated_at: datetime = field(default_factory=datetime.now)
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典
        
        将RankData实例转换为字典格式，便于JSON序列化。
        
        Returns:
            Dict[str, Any]: 包含排行榜数据的字典，包括：
                - group_info: 群组信息字典
                - title: 排行榜标题
                - users: 用户数据字典列表
                - total_messages: 总消息数
                - generated_at: 生成时间（ISO格式字符串）
                
        Example:
            >>> rank_data = RankData(group_info, "排行榜", [], 100)
            >>> data = rank_data.to_dict()
            >>> print(data['title'])
            '排行榜'
        """
        return {
            "group_info": self.group_info.to_dict(),
            "title": self.title,
            "users": [user.to_dict() for user in self.users],
            "total_messages": self.total_messages,
            "generated_at": self.generated_at.isoformat()
        }
