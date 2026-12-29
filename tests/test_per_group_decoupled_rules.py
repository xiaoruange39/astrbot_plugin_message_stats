import asyncio
import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock


REPO_ROOT = Path(__file__).parents[1]
UTILS_DIR = REPO_ROOT / "utils"


def _ensure_astrbot_stub():
    try:
        import orjson  # noqa: F401
    except ImportError:
        orjson_stub = ModuleType("orjson")
        orjson_stub.loads = json.loads
        orjson_stub.dumps = lambda obj: json.dumps(obj, ensure_ascii=False).encode("utf-8")
        sys.modules["orjson"] = orjson_stub

    try:
        import astrbot.api  # noqa: F401
        return
    except ImportError:
        pass
    astrbot = ModuleType("astrbot")
    api = ModuleType("astrbot.api")
    api.logger = SimpleNamespace(
        debug=lambda *a, **kw: None,
        info=lambda *a, **kw: None,
        warning=lambda *a, **kw: None,
        error=lambda *a, **kw: None,
    )
    event = ModuleType("astrbot.api.event")
    event.AstrMessageEvent = object
    event.MessageChain = object
    event.filter = SimpleNamespace()
    api.event = event
    star = ModuleType("astrbot.api.star")
    star.StarTools = SimpleNamespace(get_data_dir=lambda name: str(REPO_ROOT / "data"))
    api.star = star
    astrbot.api = api
    sys.modules.update(
        {
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.event": event,
            "astrbot.api.star": star,
        }
    )


def _load_modules():
    _ensure_astrbot_stub()
    pkg_name = "ms_decoupled_rules_pkg"
    if pkg_name not in sys.modules:
        pkg = ModuleType(pkg_name)
        pkg.__path__ = [str(REPO_ROOT)]
        sys.modules[pkg_name] = pkg
        utils_pkg = ModuleType(f"{pkg_name}.utils")
        utils_pkg.__path__ = [str(UTILS_DIR)]
        sys.modules[f"{pkg_name}.utils"] = utils_pkg

    loaded = {}
    for mod_name in (
        "constants",
        "group_id_utils",
        "exception_handlers",
        "date_utils",
        "models",
        "event_snapshot",
        "qq_title_helper",
        "llm_analyzer",
        "data_manager",
        "image_generator",
        "timer_manager",
        "stats_mixin",
    ):
        full = f"{pkg_name}.utils.{mod_name}"
        if full in sys.modules:
            loaded[mod_name] = sys.modules[full]
            continue
        spec = importlib.util.spec_from_file_location(
            full, UTILS_DIR / f"{mod_name}.py"
        )
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        sys.modules[full] = module
        spec.loader.exec_module(module)
        loaded[mod_name] = module
    return loaded


MODS = _load_modules()
models = MODS["models"]
event_snapshot = MODS["event_snapshot"]
llm_analyzer = MODS["llm_analyzer"]
data_manager = MODS["data_manager"]
image_generator = MODS["image_generator"]
timer_manager = MODS["timer_manager"]
stats_mixin = MODS["stats_mixin"]


class UnifiedGroupRuleSchemaTests(unittest.TestCase):
    def test_schema_fuses_timer_tasks_with_decoupled_settings_and_umo_picker(self):
        schema = json.loads((REPO_ROOT / "_conf_schema.json").read_text(encoding="utf-8-sig"))
        self.assertNotIn("llm_group_title_styles", schema)
        self.assertIn("timer_tasks", schema)

        timer_schema = schema["timer_tasks"]
        self.assertEqual(timer_schema["type"], "template_list")
        self.assertTrue(timer_schema.get("full_width"))

        expected_decoupled_keys = (
            "rule_name",
            "enabled",
            "apply_to_all_groups",
            "target_groups",
            "push_enabled",
            "push_time",
            "rank_type",
            "theme",
            "rand",
            "rank_trend_enabled",
            "rank_trend_days",
            "count_emoji_reactions",
            "title_style",
            "custom_prompt",
            "llm_refresh_period",
        )
        for tpl_key in ("rank_push", "all_groups_rule", "group_override"):
            self.assertIn(tpl_key, timer_schema["templates"])
            items = timer_schema["templates"][tpl_key]["items"]
            for key in expected_decoupled_keys:
                self.assertIn(key, items, f"{tpl_key} 缺少字段 {key}")
            self.assertEqual(items["target_groups"].get("_special"), "umo")
            self.assertEqual(items["target_groups"].get("items"), {"type": "string"})

        # 保障旧版已持久化的 rank_push 配置在前端补全默认值时仍保持 push_enabled=True
        self.assertTrue(timer_schema["templates"]["rank_push"]["items"]["push_enabled"]["default"])
        self.assertTrue(timer_schema["templates"]["all_groups_rule"]["items"]["apply_to_all_groups"]["default"])
        self.assertFalse(timer_schema["templates"]["group_override"]["items"]["push_enabled"]["default"])

        # 屏蔽群列表同样支持 UMO 选择器
        self.assertEqual(schema["blocked_groups"].get("_special"), "umo")


class PerGroupConfigResolutionTests(unittest.TestCase):
    def test_legacy_rank_push_preserves_push_enabled_while_group_override_does_not_push(self):
        legacy_cfg = models.PluginConfig.from_dict(
            {
                "timer_tasks": [
                    {
                        "__template_key": "rank_push",
                        "enabled": True,
                        "push_time": "23:55",
                        "target_groups": ["205099024", "1081839722", "694783378"],
                        "rank_type": "daily",
                    }
                ]
            }
        )
        self.assertTrue(legacy_cfg.timer_enabled)
        self.assertTrue(legacy_cfg.timer_tasks[0].push_enabled)
        self.assertEqual(legacy_cfg.timer_push_time, "23:55")

        style_only_cfg = models.PluginConfig.from_dict(
            {
                "timer_tasks": [
                    {
                        "__template_key": "group_override",
                        "enabled": True,
                        "target_groups": ["Amy:GroupMessage:1081839722"],
                        "theme": "scrapbook",
                    }
                ]
            }
        )
        self.assertFalse(style_only_cfg.timer_enabled)
        self.assertFalse(style_only_cfg.timer_tasks[0].push_enabled)
        self.assertEqual(style_only_cfg.resolve_for_group("1081839722").theme, "scrapbook")

    def test_specificity_precedence_single_beats_multi_beats_all_beats_global(self):
        # 故意将单群规则放在最前面、全群规则放在最后面，验证单群 > 多群 > 全群 > 全局默认的严格优先级
        cfg = models.PluginConfig.from_dict(
            {
                "theme": "default",
                "rand": 20,
                "rank_trend_enabled": True,
                "rank_trend_days": 7,
                "count_emoji_reactions": False,
                "llm_title_style": "default",
                "llm_refresh_period": "daily",
                "timer_tasks": [
                    {
                        "__template_key": "group_override",
                        "enabled": True,
                        "target_groups": ["Amy:GroupMessage:1081839722"],
                        "push_enabled": False,
                        "theme": "scrapbook",
                        "rand": 12,
                        "rank_trend_enabled": "false",
                        "count_emoji_reactions": "true",
                        "title_style": "literary",
                        "llm_refresh_period": "monthly",
                    },
                    {
                        "__template_key": "rank_push",
                        "enabled": True,
                        "target_groups": ["1081839722", "694783378"],
                        "push_enabled": True,
                        "push_time": "23:55",
                        "theme": "geek",
                        "rand": 30,
                        "rank_trend_days": 14,
                        "title_style": "cyber",
                    },
                    {
                        "__template_key": "all_groups_rule",
                        "enabled": True,
                        "apply_to_all_groups": True,
                        "push_enabled": False,
                        "theme": "snow",
                        "rand": 25,
                        "rank_trend_days": 10,
                        "count_emoji_reactions": "false",
                        "title_style": "abstract",
                        "llm_refresh_period": "weekly",
                    },
                ],
            }
        )

        # 1) 1081839722：单群规则覆盖 theme/rand/trend_enabled/emoji/title_style/period，未在单群规则设置的 rank_trend_days 继承多群规则 14
        g_single = cfg.resolve_for_group("1081839722")
        self.assertEqual(g_single.theme, "scrapbook")
        self.assertEqual(g_single.rand, 12)
        self.assertFalse(g_single.rank_trend_enabled)
        self.assertEqual(g_single.rank_trend_days, 14)
        self.assertTrue(g_single.count_emoji_reactions)
        self.assertEqual(g_single.llm_title_style, "literary")
        self.assertEqual(g_single.llm_refresh_period, "monthly")

        # 2) 694783378：命中多群规则（覆盖全群规则的 theme/rand/trend_days/title_style，继承全群规则的 weekly 刷新周期）
        g_multi = cfg.resolve_for_group("694783378")
        self.assertEqual(g_multi.theme, "geek")
        self.assertEqual(g_multi.rand, 30)
        self.assertTrue(g_multi.rank_trend_enabled)
        self.assertEqual(g_multi.rank_trend_days, 14)
        self.assertFalse(g_multi.count_emoji_reactions)
        self.assertEqual(g_multi.llm_title_style, "cyber")
        self.assertEqual(g_multi.llm_refresh_period, "weekly")

        # 3) 999888777：未单独指名，自动命中全群规则（snow / 25 / 10天 / abstract / weekly）
        g_all = cfg.resolve_for_group("999888777")
        self.assertEqual(g_all.theme, "snow")
        self.assertEqual(g_all.rand, 25)
        self.assertEqual(g_all.rank_trend_days, 10)
        self.assertEqual(g_all.llm_title_style, "abstract")
        self.assertEqual(g_all.llm_refresh_period, "weekly")

        # 4) upsert_group_rule 动态修改与自动回收空卡片
        cfg.upsert_group_rule("555444333", unified_msg_origin="Amy:GroupMessage:555444333", theme="geek_light", rand=8)
        g_up = cfg.resolve_for_group("555444333")
        self.assertEqual(g_up.theme, "geek_light")
        self.assertEqual(g_up.rand, 8)

        count_before_reset = len(cfg.timer_tasks)
        cfg.upsert_group_rule("555444333", theme="follow_global", rand=0)
        self.assertEqual(len(cfg.timer_tasks), count_before_reset - 1)
        self.assertEqual(cfg.resolve_for_group("555444333").theme, "snow")


class RuntimePerGroupDecouplingTests(unittest.TestCase):
    def test_per_group_theme_rendering_and_emoji_reaction_decoupling(self):
        cfg = models.PluginConfig.from_dict(
            {
                "theme": "snow",
                "count_emoji_reactions": False,
                "timer_tasks": [
                    {
                        "__template_key": "group_override",
                        "enabled": True,
                        "target_groups": ["Amy:GroupMessage:1081839722"],
                        "theme": "scrapbook",
                        "count_emoji_reactions": "true",
                    },
                    {
                        "__template_key": "group_override",
                        "enabled": True,
                        "target_groups": ["694783378"],
                        "theme": "geek",
                        "count_emoji_reactions": "false",
                    },
                ],
            }
        )

        # 1) 验证不同群渲染排行榜与个人统计卡片自动使用各自独立主题
        gen = image_generator.ImageGenerator(cfg)
        asyncio.run(gen._init_jinja2_env())

        u = models.UserData(user_id="2388054680", nickname="艾米")
        u.add_message(models.MessageDate.from_date(date.today()))

        html_scrap = asyncio.run(
            gen._generate_html(
                [u],
                models.GroupInfo("1081839722", "阿比多斯学生会", unified_msg_origin="Amy:GroupMessage:1081839722"),
                "今日发言榜单",
            )
        )
        self.assertIn("ruled-sheet", html_scrap)
        self.assertIn("NotebookJasonHand", html_scrap)

        html_geek = asyncio.run(
            gen._generate_html(
                [u],
                models.GroupInfo("694783378", "雪桃软糖厂"),
                "今日发言榜单",
            )
        )
        self.assertIn("--geek-font", html_geek)
        self.assertIn("GeekChakraPetch", html_geek)

        html_snow = asyncio.run(
            gen._generate_html(
                [u],
                models.GroupInfo("123180736", "闲聊群"),
                "今日发言榜单",
            )
        )
        self.assertNotIn("ruled-sheet", html_snow)
        self.assertNotIn("--geek-font", html_snow)

        p_scrap = asyncio.run(
            gen.build_personal_stats_html(
                {
                    "group_id": "1081839722",
                    "nickname": "艾米",
                    "user_id": "2388054680",
                    "avatar_url": "",
                    "total": 10,
                    "daily": 5,
                    "yesterday": 5,
                    "weekly": 10,
                    "monthly": 10,
                    "active_days": 2,
                    "last_date": "2026-12-30",
                    "llm_title": "首席摸鱼官",
                    "llm_color": "#38BDF8",
                    "rank": 1,
                    "percentage": "100.0",
                }
            )
        )
        self.assertIn("wire-o-unit", p_scrap)
        self.assertIn("highlighter-title", p_scrap)

        # 2) 验证贴表情回应统计按群解耦
        fake_reaction_event = SimpleNamespace(
            message_obj=SimpleNamespace(
                raw_message={
                    "post_type": "notice",
                    "notice_type": "group_msg_emoji_like",
                    "is_add": True,
                },
                message=[],
            )
        )
        g1_cfg = cfg.resolve_for_group("1081839722")
        g2_cfg = cfg.resolve_for_group("694783378")
        self.assertFalse(
            event_snapshot.should_skip_emoji_reaction_event(
                fake_reaction_event,
                count_emoji_reactions=g1_cfg.count_emoji_reactions,
            )
        )
        self.assertTrue(
            event_snapshot.should_skip_emoji_reaction_event(
                fake_reaction_event,
                count_emoji_reactions=g2_cfg.count_emoji_reactions,
            )
        )

    def test_all_groups_push_umo_registration_blocked_filter_and_per_group_overrides(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            dm = data_manager.DataManager(tmpdir)
            asyncio.run(dm.initialize())

            today = date.today()
            # 在 3 个群写入 6 名用户的数据（其中 878989238 将通过 UMO 格式屏蔽）
            for gid, gname in (
                ("1081839722", "阿比多斯"),
                ("694783378", "软糖厂"),
                ("878989238", "屏蔽测试群"),
            ):
                users = []
                for idx in range(1, 7):
                    u = models.UserData(user_id=f"1000{idx}", nickname=f"成员{idx}")
                    # 近 2 天发言显著高于 10 天前，以产生上升趋势
                    for _ in range(8 - idx):
                        u.add_message(models.MessageDate.from_date(today))
                    u.add_message(models.MessageDate.from_date(today - timedelta(days=10)))
                    users.append(u)
                asyncio.run(dm.save_group_data(gid, users, group_name=gname))

            rendered_records = []
            fake_img = Path(tmpdir) / "push_rank.png"

            async def _fake_gen_rank(users, group_info, title, uid, token_usage, titles_map):
                rendered_records.append(
                    {
                        "group_id": group_info.group_id,
                        "umo": group_info.unified_msg_origin,
                        "user_count": len(users),
                        "has_trend": any(bool(u.display_trend_label) for u in users),
                    }
                )
                fake_img.write_bytes(b"PNG")
                return str(fake_img)

            sent_targets = []

            async def _fake_send_message(target, chain):
                sent_targets.append(target)
                return True

            context = SimpleNamespace(send_message=_fake_send_message)
            img_gen = SimpleNamespace(generate_rank_image=_fake_gen_rank)

            tm = timer_manager.TimerManager(
                dm,
                img_gen,
                context=context,
                group_unified_msg_origins={
                    "694783378": "Amy:GroupMessage:694783378",
                },
            )

            try:
                cfg = models.PluginConfig.from_dict(
                    {
                        "rand": 5,
                        "rank_trend_enabled": True,
                        "rank_trend_days": 7,
                        "blocked_groups": ["Amy:GroupMessage:878989238"],
                        "timer_tasks": [
                            {
                                "__template_key": "all_groups_rule",
                                "enabled": True,
                                "apply_to_all_groups": True,
                                "push_enabled": True,
                                "push_time": "23:55",
                                "rank_type": "total",
                            },
                            {
                                "__template_key": "group_override",
                                "enabled": True,
                                "target_groups": ["Amy:GroupMessage:1081839722"],
                                "push_enabled": False,
                                "rand": 2,
                                "rank_trend_enabled": "false",
                            },
                        ],
                    }
                )

                # 仅 push_enabled=True 的 all_groups_rule 会成为定时推送任务
                enabled_push = tm._get_enabled_timer_tasks(cfg)
                self.assertEqual(len(enabled_push), 1)
                self.assertTrue(tm._validate_timer_config(cfg))

                # 预先把单群卡片里的 UMO 提取也验证一下：手动执行一次推送
                self.assertTrue(asyncio.run(tm.manual_push(cfg)))

                # 已屏蔽群 878989238 不会收到推送；其余 2 个群各收到 1 次推送
                by_gid = {r["group_id"]: r for r in rendered_records}
                self.assertEqual(set(by_gid.keys()), {"1081839722", "694783378"})

                # 1081839722 应用了单群解耦的 rand=2 与 rank_trend_enabled=False
                self.assertEqual(by_gid["1081839722"]["user_count"], 2)
                self.assertFalse(by_gid["1081839722"]["has_trend"])

                # 694783378 继承全局 rand=5 与 rank_trend_enabled=True
                self.assertEqual(by_gid["694783378"]["user_count"], 5)
                self.assertTrue(by_gid["694783378"]["has_trend"])
            finally:
                asyncio.run(tm.stop_timer())
                asyncio.run(dm.flush_all())

    def test_preload_known_groups_from_astrbot_sqlite_db(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            astrbot_data_dir = Path(tmpdir) / "data"
            plugin_data_dir = astrbot_data_dir / "plugin_data" / "message_stats"
            plugin_data_dir.mkdir(parents=True)
            db_path = astrbot_data_dir / "data_v4.db"

            conn = sqlite3.connect(str(db_path))
            conn.execute(
                "CREATE TABLE umo_aliases (id INTEGER PRIMARY KEY, umo TEXT, auto_name TEXT, user_alias TEXT)"
            )
            conn.execute(
                "CREATE TABLE umo_senders (id INTEGER PRIMARY KEY, umo TEXT, sender_id TEXT, sender_name TEXT)"
            )
            conn.executemany(
                "INSERT INTO umo_aliases (umo, auto_name, user_alias) VALUES (?, ?, ?)",
                [
                    ("Amy:GroupMessage:1081839722", "阿比多斯学生会", None),
                    ("Amy:GroupMessage:694783378", "旧群名", "雪桃软糖厂"),
                    ("Amy:FriendMessage:2388054680", "私聊好友", None),
                ],
            )
            conn.execute(
                "INSERT INTO umo_senders (umo, sender_id, sender_name) VALUES (?, ?, ?)",
                ("Amy:GroupMessage:123180736", "3970706156", "群友A"),
            )
            conn.commit()
            conn.close()

            class DummyHost(stats_mixin.StatsMixin):
                pass

            host = DummyHost()
            host.plugin_config = models.PluginConfig()
            host.data_manager = SimpleNamespace(data_dir=plugin_data_dir)
            host.group_unified_msg_origins = {}
            host._web_group_name_cache = {}
            host._umo_dirty = False
            host._group_names_dirty = False
            host.logger = SimpleNamespace(
                info=lambda *a, **kw: None,
                debug=lambda *a, **kw: None,
                warning=lambda *a, **kw: None,
            )

            discovered = host._preload_known_groups_from_astrbot_db()
            self.assertEqual(discovered, 3)
            self.assertEqual(
                host.group_unified_msg_origins.get("1081839722"),
                "Amy:GroupMessage:1081839722",
            )
            self.assertEqual(
                host.group_unified_msg_origins.get("694783378"),
                "Amy:GroupMessage:694783378",
            )
            self.assertEqual(
                host.group_unified_msg_origins.get("123180736"),
                "Amy:GroupMessage:123180736",
            )
            # 私聊会话绝不混入群聊映射
            self.assertNotIn("2388054680", host.group_unified_msg_origins)
            # 群名称优先取 user_alias，其次 auto_name
            self.assertEqual(host._web_group_name_cache.get("1081839722"), "阿比多斯学生会")
            self.assertEqual(host._web_group_name_cache.get("694783378"), "雪桃软糖厂")


if __name__ == "__main__":
    unittest.main()
