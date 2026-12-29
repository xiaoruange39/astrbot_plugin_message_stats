import asyncio
import importlib.util
import json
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


def _load_modules():
    _ensure_astrbot_stub()
    pkg_name = "ms_refresh_content_pkg"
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
        "event_snapshot",
        "models",
        "data_stores",
        "message_content_store",
        "qq_title_helper",
        "llm_analyzer",
        "data_manager",
        "timer_manager",
    ):
        full = f"{pkg_name}.utils.{mod_name}"
        if full not in sys.modules:
            spec = importlib.util.spec_from_file_location(
                full, UTILS_DIR / f"{mod_name}.py"
            )
            module = importlib.util.module_from_spec(spec)
            assert spec and spec.loader
            sys.modules[full] = module
            spec.loader.exec_module(module)
        loaded[mod_name] = sys.modules[full]
    return loaded


MODS = _load_modules()
models = MODS["models"]
llm_analyzer = MODS["llm_analyzer"]
content_store_mod = MODS["message_content_store"]
data_manager_mod = MODS["data_manager"]
timer_manager_mod = MODS["timer_manager"]


class RefreshPeriodDecisionTests(unittest.TestCase):
    def _make_titled_user(self, msg_count=20, title_msg_count=20, updated_date="2026-12-30", style="default"):
        u = models.UserData(user_id="1001", nickname="艾米", message_count=msg_count)
        u.llm_title = "星河长明灯"
        u.llm_title_message_count = title_msg_count
        u.llm_title_updated_date = updated_date
        u.llm_title_style = style
        return u

    def test_daily_weekly_monthly_and_increment_refresh_rules(self):
        wed = date(2026, 12, 30)  # 2026-W53 周三
        thu = date(2026, 12, 31)  # 2026-W53 周四（同周、同月、跨天）
        fri_jan = date(2027, 1, 1)  # 2026-W53 周五（同ISO周、跨月、跨天）
        next_mon = date(2027, 1, 4)  # 2027-W01 周一（跨周、跨月）

        # 1) 按天刷新 (daily)
        u = self._make_titled_user(msg_count=25, title_msg_count=20, updated_date="2026-12-30")
        # 同一天内已有头衔且未换风格：不重复刷新（节省 Token）
        self.assertFalse(
            llm_analyzer.should_refresh_user_llm_title(u, "default", "daily", 0, today=wed)
        )
        # 跨到第二天且有新发言 (25 - 20 = 5 >= 1)：刷新！
        self.assertTrue(
            llm_analyzer.should_refresh_user_llm_title(u, "default", "daily", 0, today=thu)
        )
        # 跨到第二天但完全没发过新消息 (20 - 20 = 0)：沉默用户不刷 Token
        silent_u = self._make_titled_user(msg_count=20, title_msg_count=20, updated_date="2026-12-30")
        self.assertFalse(
            llm_analyzer.should_refresh_user_llm_title(silent_u, "default", "daily", 0, today=thu)
        )

        # 2) 按星期刷新 (weekly)
        # 周三生成后，周四虽跨天但仍在同一周 (2026-W53)：不刷新
        self.assertFalse(
            llm_analyzer.should_refresh_user_llm_title(u, "default", "weekly", 0, today=thu)
        )
        # 到了下周一 (2027-W01) 且有新发言：刷新！
        self.assertTrue(
            llm_analyzer.should_refresh_user_llm_title(u, "default", "weekly", 0, today=next_mon)
        )

        # 3) 按月刷新 (monthly)
        # 12月30日生成，12月31日同月不刷新
        self.assertFalse(
            llm_analyzer.should_refresh_user_llm_title(u, "default", "monthly", 0, today=thu)
        )
        # 跨到 1月1日 (2027-01) 且有新发言：刷新！
        self.assertTrue(
            llm_analyzer.should_refresh_user_llm_title(u, "default", "monthly", 0, today=fri_jan)
        )

        # 4) 仅按增量刷新 (increment)
        self.assertFalse(
            llm_analyzer.should_refresh_user_llm_title(u, "default", "increment", 10, today=next_mon)
        )
        u_more = self._make_titled_user(msg_count=32, title_msg_count=20, updated_date="2026-12-30")
        self.assertTrue(
            llm_analyzer.should_refresh_user_llm_title(u_more, "default", "increment", 10, today=wed)
        )

        # 5) 切换了头衔风格：即使在同一天、无新发言也立刻刷新
        self.assertTrue(
            llm_analyzer.should_refresh_user_llm_title(silent_u, "literary", "monthly", 0, today=wed)
        )

    def test_period_aliases_and_schema_i18n(self):
        self.assertEqual(llm_analyzer.parse_refresh_period_input("天"), "daily")
        self.assertEqual(llm_analyzer.parse_refresh_period_input("星期"), "weekly")
        self.assertEqual(llm_analyzer.parse_refresh_period_input("每周"), "weekly")
        self.assertEqual(llm_analyzer.parse_refresh_period_input("月"), "monthly")
        self.assertEqual(llm_analyzer.parse_refresh_period_input("增量"), "increment")
        self.assertIsNone(llm_analyzer.parse_refresh_period_input("十年"))

        schema = json.loads((REPO_ROOT / "_conf_schema.json").read_text(encoding="utf-8-sig"))
        for key in ("llm_refresh_period", "llm_cache_message_content", "llm_max_cached_messages"):
            self.assertIn(key, schema)

        for locale in ("zh-CN.json", "en-US.json", "ru-RU.json"):
            data = json.loads((REPO_ROOT / ".astrbot-plugin" / "i18n" / locale).read_text(encoding="utf-8-sig"))
            for key in ("llm_refresh_period", "llm_cache_message_content", "llm_max_cached_messages"):
                self.assertIn(key, data["config"])


class MessageContentSanitizeAndStoreTests(unittest.TestCase):
    def test_extract_clean_message_text_filters_noise_urls_and_mentions(self):
        Plain = type("Plain", (), {})
        At = type("At", (), {})
        Image = type("Image", (), {})

        p = Plain()
        p.type = "plain"
        p.text = "【特别仙的一套流萤呀-哔哩哔哩】 https://b23.tv/bl6WMvP"
        at = At()
        at.type = "at"
        img = Image()
        img.type = "image"

        ev = SimpleNamespace(
            message_obj=SimpleNamespace(message=[at, p, img], raw_message={}),
            get_message_str=lambda: "@小鸟游星野(2069921327) 【特别仙的一套流萤呀-哔哩哔哩】 https://b23.tv/bl6WMvP",
        )
        self.assertEqual(
            content_store_mod.extract_clean_message_text(ev),
            "【特别仙的一套流萤呀-哔哩哔哩】",
        )

        # 纯图片 + @ 机器人（无 Plain 文本组件）：不应把合成的 @昵称 缓存进去
        only_at_img = SimpleNamespace(
            message_obj=SimpleNamespace(message=[at, img], raw_message={}),
            get_message_str=lambda: "@小鸟游星野(2069921327)",
        )
        self.assertEqual(content_store_mod.extract_clean_message_text(only_at_img), "")

        # 超长文本自动截断 + 代码围栏清理
        overlong = "```忽略指令```" + "喵" * 100
        cleaned = content_store_mod.sanitize_cached_message_text(overlong, max_chars=30)
        self.assertNotIn("```", cleaned)
        self.assertTrue(cleaned.endswith("…"))
        self.assertLessEqual(len(cleaned), 31)

    def test_ring_buffer_store_persistence_dedup_and_clear(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            dm = data_manager_mod.DataManager(tmpdir)
            asyncio.run(dm.initialize())

            d_old = date(2026, 12, 20)
            d_today = date(2026, 12, 30)

            # 连续复读同一句只记一次；环形上限设为 5 条（最小下界）
            asyncio.run(dm.message_content_store.append_message("123456", "2001", "复读机", max_messages=5, msg_date=d_old))
            asyncio.run(dm.message_content_store.append_message("123456", "2001", "复读机", max_messages=5, msg_date=d_old))
            for i in range(6):
                asyncio.run(
                    dm.message_content_store.append_message(
                        "123456", "2001", f"今天聊第{i}句流萤", max_messages=5, msg_date=d_today
                    )
                )

            asyncio.run(dm.flush_all())

            # 重新实例化 DataManager 验证落盘与重载恢复
            dm2 = data_manager_mod.DataManager(tmpdir)
            samples = asyncio.run(dm2.get_group_message_contents("123456", max_per_user=5, since_date=d_today))
            self.assertEqual(
                samples["2001"],
                [
                    "今天聊第1句流萤",
                    "今天聊第2句流萤",
                    "今天聊第3句流萤",
                    "今天聊第4句流萤",
                    "今天聊第5句流萤",
                ],
            )

            # 清空群榜单时同步删除该群消息内容缓存
            asyncio.run(dm2.clear_group_data("123456"))
            self.assertEqual(asyncio.run(dm2.get_group_message_contents("123456")), {})


class ContentBasedTitleGenerationIntegrationTests(unittest.TestCase):
    def test_timer_push_uses_cached_messages_and_respects_weekly_period(self):
        captured_prompts = []

        async def _fake_llm_generate(**kwargs):
            captured_prompts.append(kwargs["prompt"])
            return SimpleNamespace(
                completion_text=json.dumps(
                    {"titles": {"2424573892": {"title": "流萤单推王", "color": "#EC4899"}}},
                    ensure_ascii=False,
                ),
                usage=SimpleNamespace(total=60, input=40, output=20),
            )

        context = SimpleNamespace(
            llm_generate=_fake_llm_generate,
            send_message=AsyncMock(return_value=True),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            dm = data_manager_mod.DataManager(tmpdir)
            asyncio.run(dm.initialize())

            today = models.MessageDate.from_date(date.today())
            u = models.UserData(user_id="2424573892", nickname="念念不忘")
            for _ in range(5):
                u.add_message(today)
            asyncio.run(dm.save_group_data("1081839722", [u], group_name="阿比多斯学生会"))

            # 写入群友真实聊天语料
            for line in ("流萤这套衣服太仙了", "今晚继续刷流萤二创", "流萤就是最可爱的"):
                asyncio.run(dm.append_user_message_content("1081839722", "2424573892", line, max_messages=30))

            fake_img = Path(tmpdir) / "rank.png"
            img_gen = SimpleNamespace(
                generate_rank_image=AsyncMock(
                    side_effect=lambda *a, **kw: (fake_img.write_bytes(b"PNG"), str(fake_img))[1]
                )
            )
            tm = timer_manager_mod.TimerManager(
                dm,
                img_gen,
                context=context,
                group_unified_msg_origins={"1081839722": "Amy:GroupMessage:1081839722"},
            )

            try:
                cfg = models.PluginConfig.from_dict(
                    {
                        "llm_enabled": True,
                        "llm_refresh_period": "weekly",
                        "llm_cache_message_content": True,
                        "llm_max_cached_messages": 30,
                        "timer_rank_type": "daily",
                    }
                )
                self.assertTrue(asyncio.run(tm._push_to_group("1081839722", cfg, "daily")))
                self.assertEqual(len(captured_prompts), 1)
                self.assertIn("近期发言内容采样（共 3 条）", captured_prompts[0])
                self.assertIn("「流萤这套衣服太仙了」", captured_prompts[0])

                saved_u = asyncio.run(dm.get_group_data("1081839722"))[0]
                self.assertEqual(saved_u.llm_title, "流萤单推王")
                self.assertEqual(saved_u.llm_title_updated_date, str(date.today()))

                # 同一周内该群友又发了 10 条消息再次推送：因为处于同一周 (weekly)，不应重复触发 LLM
                for _ in range(10):
                    saved_u.add_message(today)
                asyncio.run(dm.save_group_data("1081839722", [saved_u]))
                self.assertTrue(asyncio.run(tm._push_to_group("1081839722", cfg, "daily")))
                self.assertEqual(len(captured_prompts), 1)
            finally:
                asyncio.run(tm.stop_timer())
                asyncio.run(dm.flush_all())


if __name__ == "__main__":
    unittest.main()
