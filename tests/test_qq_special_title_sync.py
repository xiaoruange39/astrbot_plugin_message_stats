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
    """模拟 OneBot v11 (CQHttp) 客户端，记录所有 call_action 调用并维护模拟群头衔状态。"""

    def __init__(
        self,
        bot_qq: int = 10001,
        role_by_group=None,
        fail_users=None,
        initial_titles=None,
        member_list_by_group=None,
    ):
        self.bot_qq = bot_qq
        self.role_by_group = dict(role_by_group or {})
        self.fail_users = set(fail_users or ())
        self.live_titles = dict(initial_titles or {})
        self.member_list_by_group = (
            {int(g): list(uids) for g, uids in member_list_by_group.items()}
            if member_list_by_group
            else None
        )
        self.calls = []
        self.api = SimpleNamespace(call_action=self._call_action)

    async def _call_action(self, action: str, **params):
        self.calls.append((action, params))
        if action == "get_login_info":
            return {"user_id": self.bot_qq, "nickname": "TestBot"}
        if action == "get_group_member_info":
            gid = params["group_id"]
            uid = params["user_id"]
            role = self.role_by_group.get(gid)
            if isinstance(role, Exception):
                raise role
            if role is None:
                raise RuntimeError("group not found")
            member_role = role if uid == self.bot_qq else "member"
            return {
                "group_id": gid,
                "user_id": uid,
                "role": member_role,
                "title": self.live_titles.get((gid, uid), ""),
            }
        if action == "get_group_member_list" and self.member_list_by_group is not None:
            gid = params["group_id"]
            if gid not in self.member_list_by_group:
                raise RuntimeError("group not found")
            role = self.role_by_group.get(gid, "member")
            result = [
                {
                    "group_id": gid,
                    "user_id": self.bot_qq,
                    "role": role,
                    "title": "",
                }
            ]
            for uid in self.member_list_by_group[gid]:
                result.append(
                    {
                        "group_id": gid,
                        "user_id": uid,
                        "role": "member",
                        "title": self.live_titles.get((gid, uid), ""),
                    }
                )
            return result
        if action == "set_group_special_title":
            if params["user_id"] in self.fail_users:
                raise RuntimeError("ActionFailed: member not found")
            self.live_titles[(params["group_id"], params["user_id"])] = params["special_title"]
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


class QQTitleBackupRestoreAndBlacklistTests(unittest.TestCase):
    def test_schema_and_i18n_contain_llm_title_blocked_users(self):
        schema_path = REPO_ROOT / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8-sig"))
        self.assertIn("llm_title_blocked_users", schema)
        self.assertEqual(schema["llm_title_blocked_users"]["type"], "list")
        self.assertEqual(schema["llm_title_blocked_users"]["default"], [])

        for locale in ("zh-CN.json", "en-US.json", "ru-RU.json"):
            i18n_path = REPO_ROOT / ".astrbot-plugin" / "i18n" / locale
            data = json.loads(i18n_path.read_text(encoding="utf-8-sig"))
            self.assertIn("llm_title_blocked_users", data["config"])
            self.assertTrue(data["config"]["llm_title_blocked_users"]["description"])
            self.assertTrue(data["config"]["llm_title_blocked_users"]["hint"])

    def test_title_blacklist_global_and_group_scoped_matching(self):
        cfg = models.PluginConfig.from_dict(
            {
                "llm_title_blocked_users": [
                    "10001",
                    "1081839722:20002",
                    "napcat:GroupMessage:99887766:30003",
                ]
            }
        )
        # 全局屏蔽对任意群生效
        self.assertTrue(cfg.is_user_title_blocked("10001", "1081839722"))
        self.assertTrue(cfg.is_user_title_blocked("10001", "99887766"))
        # 单群屏蔽仅对目标群生效
        self.assertTrue(cfg.is_user_title_blocked("20002", "1081839722"))
        self.assertFalse(cfg.is_user_title_blocked("20002", "99887766"))
        self.assertTrue(cfg.is_user_title_blocked("30003", "99887766"))
        self.assertFalse(cfg.is_user_title_blocked("30003", "1081839722"))

        # 动态增删黑名单与序列化往返
        self.assertTrue(cfg.add_title_blocked_user("40004", "1081839722"))
        self.assertFalse(cfg.add_title_blocked_user("40004", "1081839722"))  # 幂等去重
        self.assertTrue(cfg.is_user_title_blocked("40004", "1081839722"))
        self.assertFalse(cfg.is_user_title_blocked("40004", "99887766"))

        # 从单群升级为全局黑名单
        self.assertTrue(cfg.add_title_blocked_user("40004", ""))
        self.assertTrue(cfg.is_user_title_blocked("40004", "99887766"))

        roundtrip = models.PluginConfig.from_dict(cfg.to_dict())
        self.assertEqual(roundtrip.llm_title_blocked_users, cfg.llm_title_blocked_users)

        # 移除黑名单
        self.assertTrue(roundtrip.remove_title_blocked_user("40004", "1081839722", remove_global=True))
        self.assertFalse(roundtrip.is_user_title_blocked("40004", "1081839722"))
        self.assertFalse(roundtrip.is_user_title_blocked("40004", "99887766"))

    def test_pre_enable_snapshot_write_lock_multi_refresh_and_full_restore(self):
        gid = 1081839722
        client = _FakeOneBotClient(
            bot_qq=999999,
            role_by_group={gid: "owner"},
            initial_titles={
                (gid, 100001): "元老",
                (gid, 100002): "",
                (gid, 100003): "吉祥物",
            },
            member_list_by_group={gid: [100001, 100002, 100003]},
        )
        context = _make_context([_make_adapter("aiocqhttp", "napcat_main", client)])

        with tempfile.TemporaryDirectory() as tmpdir:
            backup_path = Path(tmpdir) / "qq_title_backups.json"
            store = qq_title_helper.QQTitleBackupStore(backup_path)

            # 1) 开启功能前预先缓存全群原头衔
            snap1 = asyncio.run(
                qq_title_helper.snapshot_qq_group_original_titles(
                    context=context,
                    group_id=str(gid),
                    backup_store=store,
                    unified_msg_origin=f"napcat_main:GroupMessage:{gid}",
                    overwrite_unmodified=True,
                )
            )
            self.assertTrue(snap1["ok"])
            self.assertEqual(snap1["backed_up"], 3)
            self.assertEqual(store.get_original_title(gid, "100001"), "元老")
            self.assertEqual(store.get_original_title(gid, "100002"), "")
            self.assertEqual(store.get_original_title(gid, "100003"), "吉祥物")

            # 开启前群主在 QQ 内手动改了 100003 的头衔，再次预快照会同步最新原头衔
            client.live_titles[(gid, 100003)] = "镇群吉祥物"
            asyncio.run(
                qq_title_helper.snapshot_qq_group_original_titles(
                    context=context,
                    group_id=str(gid),
                    backup_store=store,
                    overwrite_unmodified=True,
                )
            )
            self.assertEqual(store.get_original_title(gid, "100003"), "镇群吉祥物")

            # 2) 开启头衔下发：第 1 天为 100001 和 100002 下发插件头衔
            synced_day1 = asyncio.run(
                qq_title_helper.sync_qq_group_special_titles(
                    context=context,
                    group_id=str(gid),
                    titles={
                        "100001": {"title": "首席摸鱼官"},
                        "100002": {"title": "斗图战神"},
                    },
                    backup_store=store,
                    delay_seconds=0,
                )
            )
            self.assertEqual(synced_day1, 2)
            self.assertEqual(client.live_titles[(gid, 100001)], "首席摸鱼官")
            self.assertEqual(client.live_titles[(gid, 100002)], "斗图战神")

            # 3) 第 2 天跨周期再次快照 + 下发新头衔：验证写保护锁绝不把第 1 天的插件头衔覆盖进原头衔备份！
            reloaded_store = qq_title_helper.QQTitleBackupStore(backup_path)
            asyncio.run(
                qq_title_helper.snapshot_qq_group_original_titles(
                    context=context,
                    group_id=str(gid),
                    backup_store=reloaded_store,
                    overwrite_unmodified=False,
                )
            )
            synced_day2 = asyncio.run(
                qq_title_helper.sync_qq_group_special_titles(
                    context=context,
                    group_id=str(gid),
                    titles={
                        "100001": {"title": "今日话唠王"},
                        "100002": {"title": "深夜潜行者"},
                    },
                    backup_store=reloaded_store,
                    delay_seconds=0,
                )
            )
            self.assertEqual(synced_day2, 2)
            self.assertEqual(reloaded_store.get_original_title(gid, "100001"), "元老")
            self.assertEqual(reloaded_store.get_original_title(gid, "100002"), "")

            # 4) 关闭头衔下发开关 -> 自动还原所有曾被插件修改的成员原头衔（未修改的 100003 不产生多余调用）
            calls_before_restore = len(client.calls)
            restored = asyncio.run(
                qq_title_helper.restore_qq_group_special_titles(
                    context=context,
                    backup_store=reloaded_store,
                    delay_seconds=0,
                )
            )
            self.assertEqual(restored, 2)
            self.assertEqual(client.live_titles[(gid, 100001)], "元老")
            self.assertEqual(client.live_titles[(gid, 100002)], "")
            self.assertEqual(client.live_titles[(gid, 100003)], "镇群吉祥物")
            self.assertFalse(reloaded_store.has_any_plugin_modified())

            restore_set_uids = [
                p["user_id"]
                for act, p in client.calls[calls_before_restore:]
                if act == "set_group_special_title"
            ]
            self.assertEqual(sorted(restore_set_uids), [100001, 100002])

    def test_jit_backup_without_prior_snapshot_and_single_user_blacklist_restore(self):
        gid = 1081839722
        client = _FakeOneBotClient(
            bot_qq=999999,
            role_by_group={gid: "owner"},
            initial_titles={
                (gid, 200001): "镇群之宝",
                (gid, 200002): "",
            },
        )
        context = _make_context([_make_adapter("aiocqhttp", "napcat_main", client)])

        with tempfile.TemporaryDirectory() as tmpdir:
            store = qq_title_helper.QQTitleBackupStore(Path(tmpdir) / "qq_title_backups.json")

            # 未提前调用 snapshot，直接首次下发也会先即时备份原头衔
            synced = asyncio.run(
                qq_title_helper.sync_qq_group_special_titles(
                    context=context,
                    group_id=str(gid),
                    titles={
                        "200001": {"title": "赛博剑仙"},
                        "200002": {"title": "电子幽灵"},
                    },
                    backup_store=store,
                    delay_seconds=0,
                )
            )
            self.assertEqual(synced, 2)
            self.assertEqual(store.get_original_title(gid, "200001"), "镇群之宝")
            self.assertEqual(store.get_original_title(gid, "200002"), "")

            # 200001 发送 /不想玩头衔 加入黑名单 -> 单独恢复 200001 的原头衔，不影响 200002
            restored_one = asyncio.run(
                qq_title_helper.restore_qq_group_special_titles(
                    context=context,
                    backup_store=store,
                    group_id=str(gid),
                    user_ids=["200001"],
                    delay_seconds=0,
                )
            )
            self.assertEqual(restored_one, 1)
            self.assertEqual(client.live_titles[(gid, 200001)], "镇群之宝")
            self.assertEqual(client.live_titles[(gid, 200002)], "电子幽灵")
            self.assertFalse(store.is_plugin_modified(gid, "200001"))
            self.assertTrue(store.is_plugin_modified(gid, "200002"))

    def test_timer_push_skips_title_blacklisted_user_but_keeps_in_leaderboard(self):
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
            async def _scenario():
                dm = dm_mod.DataManager(tmpdir)
                await dm.initialize()

                today = models_mod.MessageDate.from_date(date.today())
                active_user = models_mod.UserData(user_id="2842560832", nickname="正常玩头衔群友")
                active_user.add_message(today)

                opted_out_user = models_mod.UserData(user_id="3970706156", nickname="不想玩头衔群友")
                opted_out_user.add_message(today)
                opted_out_user.add_message(today)
                opted_out_user.llm_title = "历史残留头衔"
                opted_out_user.llm_title_color = "#EF4444"

                await dm.save_group_data("1081839722", [active_user, opted_out_user])

                fake_img = Path(tmpdir) / "rank.png"
                fake_img.write_bytes(b"PNG")
                captured_render_args = {}

                async def _fake_gen_rank_img(
                    users,
                    group_info,
                    title,
                    current_user_id="0",
                    token_usage=None,
                    titles=None,
                    **kwargs,
                ):
                    captured_render_args["users"] = list(users)
                    captured_render_args["titles_map"] = dict(titles or {})
                    return str(fake_img)

                img_gen = SimpleNamespace(generate_rank_image=_fake_gen_rank_img)

                client = _FakeOneBotClient(
                    bot_qq=999999,
                    role_by_group={1081839722: "owner"},
                    initial_titles={(1081839722, 2842560832): "老群员"},
                )
                context = _make_context([_make_adapter("aiocqhttp", "napcat_main", client)])
                context.send_message = AsyncMock(return_value=True)

                tm = tm_mod.TimerManager(
                    dm,
                    img_gen,
                    context=context,
                    group_unified_msg_origins={"1081839722": "napcat_main:GroupMessage:1081839722"},
                )
                try:
                    cfg = models_mod.PluginConfig.from_dict(
                        {
                            "llm_enabled": True,
                            "llm_sync_qq_title": True,
                            "llm_title_blocked_users": ["1081839722:3970706156"],
                            "timer_rank_type": "daily",
                        }
                    )
                    captured_llm_uids = []

                    async def _fake_analyze(self_analyzer, users, *args, **kwargs):
                        captured_llm_uids.extend(str(u.user_id) for u in users)
                        return (
                            {"2842560832": {"title": "摸鱼大仙", "color": "#3B82F6"}},
                            {"total_tokens": 8},
                        )

                    with patch.object(tm_mod.LLMAnalyzer, "analyze_users", new=_fake_analyze):
                        ok = await tm._push_to_group("1081839722", cfg, "daily")

                    self.assertTrue(ok)
                    # 1) 黑名单成员绝不送入 LLM 分析
                    self.assertEqual(captured_llm_uids, ["2842560832"])
                    # 2) 黑名单成员依然正常出现在排行榜列表中（发言统计不受影响），但绝不展示头衔
                    rendered_by_uid = {u.user_id: u for u in captured_render_args["users"]}
                    self.assertIn("3970706156", rendered_by_uid)
                    self.assertIn("2842560832", rendered_by_uid)
                    self.assertIsNone(rendered_by_uid["3970706156"].display_title)
                    self.assertNotIn("3970706156", captured_render_args["titles_map"])
                    self.assertEqual(
                        captured_render_args["titles_map"].get("2842560832", {}).get("title"),
                        "摸鱼大仙",
                    )
                    # 3) 仅向非黑名单成员下发 QQ 群专属头衔，且自动备份了其原头衔 "老群员"
                    set_calls = [p for act, p in client.calls if act == "set_group_special_title"]
                    self.assertEqual(len(set_calls), 1)
                    self.assertEqual(set_calls[0]["user_id"], 2842560832)
                    self.assertEqual(
                        dm.qq_title_backup_store.get_original_title("1081839722", "2842560832"),
                        "老群员",
                    )
                finally:
                    await tm.stop_timer()
                    await dm.flush_all()

            asyncio.run(_scenario())

    def test_schema_and_i18n_contain_top_n_and_interval(self):
        schema_path = REPO_ROOT / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8-sig"))
        self.assertIn("llm_title_top_n", schema)
        self.assertEqual(schema["llm_title_top_n"]["default"], 0)
        self.assertIn("llm_sync_qq_title_interval", schema)
        self.assertEqual(schema["llm_sync_qq_title_interval"]["default"], 3)

        for tmpl_key in ("rank_push", "all_groups_rule", "group_override"):
            tmpl_items = schema["timer_tasks"]["templates"][tmpl_key]["items"]
            self.assertIn("llm_title_top_n", tmpl_items)
            self.assertEqual(tmpl_items["llm_title_top_n"]["default"], 0)

        for locale in ("zh-CN.json", "en-US.json", "ru-RU.json"):
            i18n_path = REPO_ROOT / ".astrbot-plugin" / "i18n" / locale
            data = json.loads(i18n_path.read_text(encoding="utf-8-sig"))
            for key in ("llm_title_top_n", "llm_sync_qq_title_interval"):
                self.assertIn(key, data["config"])
                self.assertTrue(data["config"][key]["description"])
                self.assertTrue(data["config"][key]["hint"])

    def test_top_n_config_override_and_timer_push_only_refreshes_top_n(self):
        cfg = models.PluginConfig.from_dict(
            {
                "llm_title_top_n": 10,
                "llm_sync_qq_title_interval": 5,
                "timer_tasks": [
                    {
                        "__template_key": "group_override",
                        "enabled": True,
                        "target_groups": ["1081839722"],
                        "push_enabled": False,
                        "llm_title_top_n": 2,
                    }
                ],
            }
        )
        self.assertEqual(cfg.llm_title_top_n, 10)
        self.assertEqual(cfg.llm_sync_qq_title_interval, 5)
        self.assertEqual(cfg.resolve_for_group("1081839722").llm_title_top_n, 2)
        self.assertEqual(cfg.resolve_for_group("999999999").llm_title_top_n, 10)

        # 验证定时推送严格按排名仅对前 N 名生成/刷新头衔并下发 QQ 专属头衔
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
            async def _scenario():
                dm = dm_mod.DataManager(tmpdir)
                await dm.initialize()
                today = models_mod.MessageDate.from_date(date.today())

                specs = [
                    ("100001", "第四名", 5),
                    ("100002", "第一名", 50),
                    ("100003", "第三名", 15),
                    ("100004", "第二名", 30),
                ]
                users = []
                for uid, name, cnt in specs:
                    u = models_mod.UserData(user_id=uid, nickname=name)
                    for _ in range(cnt):
                        u.add_message(today)
                    users.append(u)
                await dm.save_group_data("1081839722", users)

                fake_img = Path(tmpdir) / "rank.png"
                fake_img.write_bytes(b"PNG")
                captured_users = []

                async def _fake_gen_img(users_arg, *args, **kwargs):
                    captured_users.extend(str(u.user_id) for u in users_arg)
                    return str(fake_img)

                client = _FakeOneBotClient(bot_qq=999999, role_by_group={1081839722: "owner"})
                context = _make_context([_make_adapter("aiocqhttp", "napcat_main", client)])
                context.send_message = AsyncMock(return_value=True)
                tm = tm_mod.TimerManager(
                    dm,
                    SimpleNamespace(generate_rank_image=_fake_gen_img),
                    context=context,
                    group_unified_msg_origins={"1081839722": "napcat_main:GroupMessage:1081839722"},
                )
                try:
                    push_cfg = models_mod.PluginConfig.from_dict(
                        {
                            "rand": 10,
                            "llm_enabled": True,
                            "llm_title_top_n": 2,
                            "llm_sync_qq_title": True,
                            "llm_sync_qq_title_interval": 0,
                            "timer_rank_type": "daily",
                        }
                    )
                    llm_called_uids = []

                    async def _fake_analyze(self_analyzer, targets, *args, **kwargs):
                        llm_called_uids.extend(str(u.user_id) for u in targets)
                        return (
                            {str(u.user_id): {"title": f"头衔{u.nickname}", "color": "#2563EB"} for u in targets},
                            {"total_tokens": 10},
                        )

                    with patch.object(tm_mod.LLMAnalyzer, "analyze_users", new=_fake_analyze):
                        ok = await tm._push_to_group("1081839722", push_cfg, "daily")

                    self.assertTrue(ok)
                    # 1) 排行榜依然展示全部 4 人（按发言数降序）
                    self.assertEqual(captured_users, ["100002", "100004", "100003", "100001"])
                    # 2) 仅前 2 名（第一名 100002、第二名 100004）触发 LLM 刷新与 QQ 群头衔下发
                    self.assertEqual(llm_called_uids, ["100002", "100004"])
                    synced_uids = [
                        p["user_id"] for act, p in client.calls if act == "set_group_special_title"
                    ]
                    self.assertEqual(synced_uids, [100002, 100004])
                finally:
                    await tm.stop_timer()
                    await dm.flush_all()

            asyncio.run(_scenario())

    def test_anti_risk_diff_skip_jitter_and_circuit_breaker(self):
        gid = 1081839722
        # 1) 验证相同头衔自动跳过 + 随机抖动限速
        client = _FakeOneBotClient(
            bot_qq=999999,
            role_by_group={gid: "owner"},
            initial_titles={
                (gid, 300001): "首席摸鱼官",  # 与目标头衔完全一致，应跳过不发写请求
                (gid, 300002): "",
                (gid, 300003): "旧头衔",
            },
        )
        context = _make_context([_make_adapter("aiocqhttp", "napcat_main", client)])
        sleep_calls = []

        async def _record_sleep(sec):
            sleep_calls.append(sec)

        with tempfile.TemporaryDirectory() as tmpdir:
            store = qq_title_helper.QQTitleBackupStore(Path(tmpdir) / "qq_title_backups.json")
            with patch.object(qq_title_helper.asyncio, "sleep", new=_record_sleep):
                synced = asyncio.run(
                    qq_title_helper.sync_qq_group_special_titles(
                        context=context,
                        group_id=str(gid),
                        titles={
                            "300001": {"title": "首席摸鱼官"},
                            "300002": {"title": "斗图战神"},
                            "300003": {"title": "新头衔"},
                        },
                        backup_store=store,
                        delay_seconds=3.0,
                        jitter=True,
                    )
                )
            self.assertEqual(synced, 2)
            set_uids = [p["user_id"] for act, p in client.calls if act == "set_group_special_title"]
            self.assertEqual(set_uids, [300002, 300003])
            # 2 个需要更新的成员之间休眠 1 次，且在 [3.0*0.85, 3.0*1.35] 抖动区间内
            self.assertEqual(len(sleep_calls), 1)
            self.assertGreaterEqual(sleep_calls[0], 3.0 * 0.85)
            self.assertLessEqual(sleep_calls[0], 3.0 * 1.35)

        # 2) 验证命中风控关键词立即熔断中止剩余请求
        risk_calls = []

        async def _risk_call_action(action, **params):
            risk_calls.append((action, params))
            if action == "get_login_info":
                return {"user_id": 999999}
            if action == "get_group_member_info":
                return {"group_id": gid, "user_id": params["user_id"], "role": "owner", "title": ""}
            if action == "set_group_special_title":
                raise RuntimeError("ActionFailed: 操作过于频繁，疑似触发风控")
            return {}

        risk_client = SimpleNamespace(api=SimpleNamespace(call_action=_risk_call_action))
        risk_ctx = _make_context([_make_adapter("aiocqhttp", "napcat_main", risk_client)])
        synced_risk = asyncio.run(
            qq_title_helper.sync_qq_group_special_titles(
                context=risk_ctx,
                group_id=str(gid),
                titles={
                    "400001": {"title": "甲"},
                    "400002": {"title": "乙"},
                    "400003": {"title": "丙"},
                    "400004": {"title": "丁"},
                },
                delay_seconds=0,
            )
        )
        self.assertEqual(synced_risk, 0)
        attempted_risk_uids = [
            p["user_id"] for act, p in risk_calls if act == "set_group_special_title"
        ]
        # 第 1 个命中风控词后立即熔断，绝不继续请求后 3 人
        self.assertEqual(attempted_risk_uids, [400001])

        # 3) 验证连续失败达到 3 次自动熔断中止剩余请求
        fail_client = _FakeOneBotClient(
            bot_qq=999999,
            role_by_group={gid: "owner"},
            fail_users={500001, 500002, 500003, 500004, 500005},
        )
        fail_ctx = _make_context([_make_adapter("aiocqhttp", "napcat_main", fail_client)])
        synced_fail = asyncio.run(
            qq_title_helper.sync_qq_group_special_titles(
                context=fail_ctx,
                group_id=str(gid),
                titles={
                    "500001": {"title": "一"},
                    "500002": {"title": "二"},
                    "500003": {"title": "三"},
                    "500004": {"title": "四"},
                    "500005": {"title": "五"},
                },
                delay_seconds=0,
                max_consecutive_failures=3,
            )
        )
        self.assertEqual(synced_fail, 0)
        attempted_fail_uids = [
            p["user_id"] for act, p in fail_client.calls if act == "set_group_special_title"
        ]
        self.assertEqual(attempted_fail_uids, [500001, 500002, 500003])


if __name__ == "__main__":
    unittest.main()
