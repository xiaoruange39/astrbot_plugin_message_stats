import asyncio
import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, patch


REPO_ROOT = Path(__file__).parents[1]
UTILS_DIR = REPO_ROOT / "utils"


def _ensure_astrbot_stub():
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
    astrbot.api = api
    sys.modules.update(
        {
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.event": event,
        }
    )


def _load_utils_modules():
    _ensure_astrbot_stub()
    pkg_name = "ms_title_test_utils"
    if pkg_name not in sys.modules:
        pkg = ModuleType(pkg_name)
        pkg.__path__ = [str(UTILS_DIR)]
        sys.modules[pkg_name] = pkg

    loaded = {}
    for mod_name in ("group_id_utils", "models", "qq_title_helper"):
        full_name = f"{pkg_name}.{mod_name}"
        spec = importlib.util.spec_from_file_location(
            full_name, UTILS_DIR / f"{mod_name}.py"
        )
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        sys.modules[full_name] = module
        spec.loader.exec_module(module)
        loaded[mod_name] = module
    return loaded["models"], loaded["qq_title_helper"]


models, qq_title_helper = _load_utils_modules()


class _FakeOneBotClient:
    """模拟 OneBot v11 (CQHttp) 客户端，记录所有 call_action 调用。"""

    def __init__(self, bot_qq: int = 10001, role_by_group=None, fail_users=None):
        self.bot_qq = bot_qq
        self.role_by_group = dict(role_by_group or {})
        self.fail_users = set(fail_users or ())
        self.calls = []
        self.api = SimpleNamespace(call_action=self._call_action)

    async def _call_action(self, action: str, **params):
        self.calls.append((action, params))
        if action == "get_login_info":
            return {"user_id": self.bot_qq, "nickname": "TestBot"}
        if action == "get_group_member_info":
            gid = params["group_id"]
            role = self.role_by_group.get(gid)
            if isinstance(role, Exception):
                raise role
            if role is None:
                raise RuntimeError("group not found")
            return {
                "group_id": gid,
                "user_id": params["user_id"],
                "role": role,
            }
        if action == "set_group_special_title":
            if params["user_id"] in self.fail_users:
                raise RuntimeError("ActionFailed: member not found")
            return {}
        raise AssertionError(f"Unexpected action: {action}")


def _make_adapter(platform_name: str, platform_id: str, client):
    return SimpleNamespace(
        meta=lambda: SimpleNamespace(name=platform_name, id=platform_id),
        get_client=lambda: client,
    )


def _make_context(adapters):
    by_id = {a.meta().id: a for a in adapters}
    return SimpleNamespace(
        get_platform_inst=lambda pid: by_id.get(pid),
        platform_manager=SimpleNamespace(
            get_insts=lambda: list(adapters),
            platform_insts=list(adapters),
        ),
    )


class QQSpecialTitleConfigTests(unittest.TestCase):
    def test_plugin_config_default_and_roundtrip(self):
        default_cfg = models.PluginConfig()
        self.assertFalse(default_cfg.llm_sync_qq_title)
        self.assertFalse(default_cfg.to_dict()["llm_sync_qq_title"])

        enabled_cfg = models.PluginConfig.from_dict({"llm_sync_qq_title": True})
        self.assertTrue(enabled_cfg.llm_sync_qq_title)
        self.assertTrue(enabled_cfg.to_dict()["llm_sync_qq_title"])

        fallback_cfg = models.PluginConfig.from_dict({})
        self.assertFalse(fallback_cfg.llm_sync_qq_title)

    def test_schema_and_i18n_contain_llm_sync_qq_title(self):
        schema_path = REPO_ROOT / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8-sig"))
        self.assertIn("llm_sync_qq_title", schema)
        self.assertEqual(schema["llm_sync_qq_title"]["type"], "bool")
        self.assertIs(schema["llm_sync_qq_title"]["default"], False)

        for locale in ("zh-CN.json", "en-US.json", "ru-RU.json"):
            i18n_path = REPO_ROOT / ".astrbot-plugin" / "i18n" / locale
            data = json.loads(i18n_path.read_text(encoding="utf-8-sig"))
            self.assertIn("llm_sync_qq_title", data["config"])
            self.assertTrue(data["config"]["llm_sync_qq_title"]["description"])
            self.assertTrue(data["config"]["llm_sync_qq_title"]["hint"])


class NormalizeQQSpecialTitleTests(unittest.TestCase):
    def test_normal_chinese_and_dict_input(self):
        self.assertEqual(
            qq_title_helper.normalize_qq_special_title(
                {"title": "  水群之王\n\t ", "color": "#EF4444"}
            ),
            "水群之王",
        )
        self.assertEqual(
            qq_title_helper.normalize_qq_special_title("宇宙无敌水王"),
            "宇宙无敌水王",
        )

    def test_truncates_overlong_chinese_ascii_and_emoji(self):
        # 超过 6 个汉字截断到 6 个汉字（18 UTF-8 字节）
        self.assertEqual(
            qq_title_helper.normalize_qq_special_title("宇宙超级无敌大水王"),
            "宇宙超级无敌",
        )
        # 纯 ASCII 最多 12 个半角字符
        self.assertEqual(
            qq_title_helper.normalize_qq_special_title("SuperWaterKing99"),
            "SuperWaterKi",
        )
        # Emoji (4 UTF-8 bytes) + 5 个汉字 (15 UTF-8 bytes) = 19 bytes > 18 bytes，自动截断不破损字符
        truncated_emoji = qq_title_helper.normalize_qq_special_title("🔥水群大魔王")
        self.assertEqual(truncated_emoji, "🔥水群大魔")
        self.assertLessEqual(len(truncated_emoji.encode("utf-8")), 18)

    def test_empty_or_whitespace_returns_empty(self):
        self.assertEqual(qq_title_helper.normalize_qq_special_title(""), "")
        self.assertEqual(qq_title_helper.normalize_qq_special_title("   \n\t "), "")
        self.assertEqual(qq_title_helper.normalize_qq_special_title(None), "")
        self.assertEqual(qq_title_helper.normalize_qq_special_title({"title": "  "}), "")


class SyncQQGroupSpecialTitlesTests(unittest.TestCase):
    def test_syncs_titles_when_bot_is_group_owner_via_umo(self):
        client = _FakeOneBotClient(bot_qq=999999, role_by_group={1081839722: "owner"})
        adapter = _make_adapter("aiocqhttp", "napcat_main", client)
        context = _make_context([adapter])

        titles = {
            "2842560832": {"title": "水群大魔王", "color": "#EF4444"},
            "123456789": {"title": "深夜潜行者", "color": "#3B82F6"},
        }
        synced = asyncio.run(
            qq_title_helper.sync_qq_group_special_titles(
                context=context,
                group_id="1081839722",
                titles=titles,
                unified_msg_origin="napcat_main:GroupMessage:1081839722",
                delay_seconds=0,
            )
        )

        self.assertEqual(synced, 2)
        set_calls = [p for act, p in client.calls if act == "set_group_special_title"]
        self.assertEqual(
            set_calls,
            [
                {
                    "group_id": 1081839722,
                    "user_id": 2842560832,
                    "special_title": "水群大魔王",
                    "duration": -1,
                },
                {
                    "group_id": 1081839722,
                    "user_id": 123456789,
                    "special_title": "深夜潜行者",
                    "duration": -1,
                },
            ],
        )

    def test_skips_when_bot_is_admin_or_member(self):
        for non_owner_role in ("admin", "member"):
            client = _FakeOneBotClient(
                bot_qq=999999, role_by_group={1081839722: non_owner_role}
            )
            adapter = _make_adapter("aiocqhttp", "napcat_main", client)
            context = _make_context([adapter])

            synced = asyncio.run(
                qq_title_helper.sync_qq_group_special_titles(
                    context=context,
                    group_id="1081839722",
                    titles={"2842560832": {"title": "话唠王", "color": "#EF4444"}},
                    unified_msg_origin="napcat_main:GroupMessage:1081839722",
                    delay_seconds=0,
                )
            )
            self.assertEqual(synced, 0)
            set_calls = [act for act, _ in client.calls if act == "set_group_special_title"]
            self.assertEqual(set_calls, [])

    def test_skips_non_aiocqhttp_platform_even_with_numeric_group_id(self):
        qq_client = _FakeOneBotClient(
            bot_qq=999999, role_by_group={123456789012345: "owner"}
        )
        qq_adapter = _make_adapter("aiocqhttp", "napcat_main", qq_client)
        discord_adapter = _make_adapter("discord", "dc_main", object())
        context = _make_context([qq_adapter, discord_adapter])

        # Discord 的频道 ID 也是纯数字，但 UMO 指向 dc_main，必须跳过且不触碰 qq_client
        synced = asyncio.run(
            qq_title_helper.sync_qq_group_special_titles(
                context=context,
                group_id="123456789012345",
                titles={"2842560832": {"title": "话唠王"}},
                unified_msg_origin="dc_main:GroupMessage:123456789012345",
                delay_seconds=0,
            )
        )
        self.assertEqual(synced, 0)
        self.assertEqual(qq_client.calls, [])

        # Telegram 负数群号与 QQ 官方 Bot openid 同样直接跳过
        for non_qq_gid in ("-1003715592711", "8E5B1C3A9D7F4021AC63BE95"):
            self.assertEqual(
                asyncio.run(
                    qq_title_helper.sync_qq_group_special_titles(
                        context=context,
                        group_id=non_qq_gid,
                        titles={"2842560832": {"title": "话唠王"}},
                        delay_seconds=0,
                    )
                ),
                0,
            )
        self.assertEqual(qq_client.calls, [])

    def test_multi_bot_fallback_picks_owner_bot(self):
        bot1 = _FakeOneBotClient(bot_qq=100001, role_by_group={1081839722: "member"})
        bot2 = _FakeOneBotClient(bot_qq=100002, role_by_group={1081839722: "owner"})
        context = _make_context(
            [
                _make_adapter("aiocqhttp", "qq_sub", bot1),
                _make_adapter("aiocqhttp", "qq_owner", bot2),
            ]
        )

        synced = asyncio.run(
            qq_title_helper.sync_qq_group_special_titles(
                context=context,
                group_id="1081839722",
                titles={"2842560832": {"title": "群聊之星"}},
                unified_msg_origin="",
                delay_seconds=0,
            )
        )
        self.assertEqual(synced, 1)
        self.assertEqual(
            [act for act, _ in bot1.calls if act == "set_group_special_title"], []
        )
        self.assertEqual(
            [act for act, _ in bot2.calls if act == "set_group_special_title"],
            ["set_group_special_title"],
        )

    def test_event_path_blocked_users_and_partial_failure_resilience(self):
        client = _FakeOneBotClient(
            bot_qq=999999,
            role_by_group={1081839722: "owner"},
            fail_users={111111111},
        )
        event = SimpleNamespace(
            get_platform_name=lambda: "aiocqhttp",
            get_self_id=lambda: "999999",
            bot=client,
        )

        titles = {
            "111111111": {"title": "退群成员"},  # 模拟调用失败
            "222222222": {"title": "屏蔽成员"},  # 在屏蔽列表中，应跳过
            "333333333": {"title": "   "},  # 空头衔，绝不下发（防止清空群头衔）
            "444444444": {"title": "活跃先锋"},  # 应正常下发成功
        }
        synced = asyncio.run(
            qq_title_helper.sync_qq_group_special_titles(
                context=None,
                group_id="1081839722",
                titles=titles,
                event=event,
                blocked_users=["222222222"],
                delay_seconds=0,
            )
        )

        self.assertEqual(synced, 1)
        # event 已经提供 get_self_id，不需要额外调用 get_login_info
        self.assertNotIn("get_login_info", [act for act, _ in client.calls])
        attempted_users = [
            p["user_id"]
            for act, p in client.calls
            if act == "set_group_special_title"
        ]
        self.assertEqual(attempted_users, [111111111, 444444444])


class TimerManagerTitleSyncIntegrationTests(unittest.TestCase):
    def test_scheduled_push_syncs_new_titles_only_when_toggle_enabled(self):
        # 加载真实包环境下的 TimerManager 与 DataManager，验证端到端定时推送联动
        pkg_root_name = "astrbot_plugin_message_stats_testpkg"
        if pkg_root_name not in sys.modules:
            pkg = ModuleType(pkg_root_name)
            pkg.__path__ = [str(REPO_ROOT)]
            sys.modules[pkg_root_name] = pkg
            utils_pkg = ModuleType(f"{pkg_root_name}.utils")
            utils_pkg.__path__ = [str(UTILS_DIR)]
            sys.modules[f"{pkg_root_name}.utils"] = utils_pkg

        def _import_sub(mod_name):
            full = f"{pkg_root_name}.utils.{mod_name}"
            if full in sys.modules:
                return sys.modules[full]
            spec = importlib.util.spec_from_file_location(
                full, UTILS_DIR / f"{mod_name}.py"
            )
            mod = importlib.util.module_from_spec(spec)
            assert spec and spec.loader
            sys.modules[full] = mod
            spec.loader.exec_module(mod)
            return mod

        dm_mod = _import_sub("data_manager")
        tm_mod = _import_sub("timer_manager")
        models_mod = _import_sub("models")

        with tempfile.TemporaryDirectory() as tmpdir:
            dm = dm_mod.DataManager(tmpdir)
            asyncio.run(dm.initialize())

            today = models_mod.MessageDate.from_date(date.today())
            user = models_mod.UserData(user_id="2842560832", nickname="测试群友")
            user.add_message(today)
            asyncio.run(dm.save_group_data("1081839722", [user]))

            fake_img = Path(tmpdir) / "rank.png"
            fake_img.write_bytes(b"PNG")
            img_gen = SimpleNamespace(
                generate_rank_image=AsyncMock(return_value=str(fake_img))
            )

            client = _FakeOneBotClient(
                bot_qq=999999, role_by_group={1081839722: "owner"}
            )
            context = _make_context(
                [_make_adapter("aiocqhttp", "napcat_main", client)]
            )
            context.send_message = AsyncMock(return_value=True)

            umo_map = {"1081839722": "napcat_main:GroupMessage:1081839722"}
            tm = tm_mod.TimerManager(dm, img_gen, context=context, group_unified_msg_origins=umo_map)
            try:
                # 1) 开关关闭时：生成并保存新头衔，但不调用 set_group_special_title
                cfg_off = models_mod.PluginConfig.from_dict(
                    {
                        "llm_enabled": True,
                        "llm_sync_qq_title": False,
                        "timer_rank_type": "daily",
                    }
                )
                with patch.object(
                    tm_mod.LLMAnalyzer,
                    "analyze_users",
                    new=AsyncMock(
                        return_value=(
                            {"2842560832": {"title": "水群新星", "color": "#3B82F6"}},
                            {"total_tokens": 10},
                        )
                    ),
                ):
                    ok = asyncio.run(tm._push_to_group("1081839722", cfg_off, "daily"))
                self.assertTrue(ok)
                self.assertEqual(
                    [act for act, _ in client.calls if act == "set_group_special_title"],
                    [],
                )

                # 模拟第二天该群友继续发言达到阈值、需要获取新头衔，且开启 llm_sync_qq_title
                fake_img.write_bytes(b"PNG")
                saved_users = asyncio.run(dm.get_group_data("1081839722"))
                saved_users[0].llm_title_updated_date = str(date.today() - timedelta(days=1))
                for _ in range(5):
                    saved_users[0].add_message(today)
                asyncio.run(dm.save_group_data("1081839722", saved_users))

                cfg_on = models_mod.PluginConfig.from_dict(
                    {
                        "llm_enabled": True,
                        "llm_min_daily_messages": 5,
                        "llm_sync_qq_title": True,
                        "timer_rank_type": "daily",
                    }
                )
                with patch.object(
                    tm_mod.LLMAnalyzer,
                    "analyze_users",
                    new=AsyncMock(
                        return_value=(
                            {"2842560832": {"title": "今日话唠王", "color": "#EF4444"}},
                            {"total_tokens": 12},
                        )
                    ),
                ):
                    ok2 = asyncio.run(tm._push_to_group("1081839722", cfg_on, "daily"))
                self.assertTrue(ok2)
                set_calls = [
                    p for act, p in client.calls if act == "set_group_special_title"
                ]
                self.assertEqual(
                    set_calls,
                    [
                        {
                            "group_id": 1081839722,
                            "user_id": 2842560832,
                            "special_title": "今日话唠王",
                            "duration": -1,
                        }
                    ],
                )
            finally:
                asyncio.run(tm.stop_timer())
                asyncio.run(dm.flush_all())


if __name__ == "__main__":
    unittest.main()
