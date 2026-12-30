import base64
import json
import logging
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).parents[1]

# 1x1 红色与蓝色有效 PNG，供缩略图缓存与 data URI 渲染测试使用
TINY_RED_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
TINY_BLUE_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPj/HwADBwIAMCbHYQAAAABJRU5ErkJggg=="
)


def _load_modules():
    pkg_name = "theme_sticker_utils"
    if pkg_name not in sys.modules:
        package = ModuleType(pkg_name)
        package.__path__ = [str(ROOT / "utils")]
        sys.modules[pkg_name] = package
    if "astrbot.api" not in sys.modules:
        astrbot_mod = sys.modules.setdefault("astrbot", ModuleType("astrbot"))
        api = ModuleType("astrbot.api")
        api.logger = logging.getLogger("theme_sticker_test")
        astrbot_mod.api = api
        sys.modules["astrbot.api"] = api

    from theme_sticker_utils import image_generator, sticker_stats_store

    return image_generator, sticker_stats_store


images, stickers_mod = _load_modules()


def _make_onebot_image_event(segments, post_type="message"):
    raw_msg = {"post_type": post_type, "message": segments}
    if post_type == "notice":
        raw_msg["notice_type"] = "group_msg_emoji_like"
    msg_obj = SimpleNamespace(raw_message=raw_msg, message=[])
    return SimpleNamespace(message_obj=msg_obj)


class StickerStatsAndThemesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.config = images.PluginConfig()
        self.generator = images.ImageGenerator(self.config)
        await self.generator._init_jinja2_env()

    def test_extract_sticker_deduplicates_changing_rkey_urls_and_skips_oversized(self):
        md5_file = "0DD7463844EA8EC8A55D8A9CE9C15C4F.jpg"
        ev1 = _make_onebot_image_event(
            [
                {
                    "type": "image",
                    "data": {
                        "file": md5_file,
                        "subType": 1,
                        "file_size": 42000,
                        "url": "https://multimedia.nt.qq.com.cn/download?appid=1407&fileid=AAA&rkey=RKEY_1",
                    },
                }
            ]
        )
        ev2 = _make_onebot_image_event(
            [
                {
                    "type": "image",
                    "data": {
                        "file": md5_file,
                        "subType": 1,
                        "file_size": 42000,
                        "url": "https://multimedia.nt.qq.com.cn/download?appid=1407&fileid=BBB&rkey=RKEY_2",
                    },
                },
                {
                    "type": "image",
                    "data": {
                        "file": "ABCDEF0123456789ABCDEF0123456789.png",
                        "subType": 0,
                        "file_size": 9 * 1024 * 1024,  # > 5MB 大照片应跳过
                        "url": "https://example.com/huge.png",
                    },
                },
            ]
        )
        items1 = stickers_mod.extract_sticker_items_from_event(ev1)
        items2 = stickers_mod.extract_sticker_items_from_event(ev2)
        self.assertEqual(len(items1), 1)
        self.assertEqual(len(items2), 1)
        self.assertEqual(items1[0]["key"], "0dd7463844ea8ec8a55d8a9ce9c15c4f")
        self.assertEqual(items1[0]["key"], items2[0]["key"])
        self.assertTrue(items1[0]["is_meme"])

        # 贴表情通知事件不应计为表情包图片
        notice_ev = _make_onebot_image_event(ev1.message_obj.raw_message["message"], post_type="notice")
        self.assertEqual(stickers_mod.extract_sticker_items_from_event(notice_ev), [])

    async def test_sticker_store_ranks_target_date_and_caches_thumbnails(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            store = stickers_mod.StickerStatsStore(Path(tmpdir))
            red_src = f"data:image/png;base64,{TINY_RED_PNG_B64}"
            blue_src = f"data:image/png;base64,{TINY_BLUE_PNG_B64}"

            day1 = date(2026, 12, 29)
            day2 = date(2026, 12, 30)

            for _ in range(4):
                await store.record_stickers(
                    "10001",
                    [{"key": "11111111111111111111111111111111", "url": red_src, "is_meme": True}],
                    msg_date=day1,
                    await_download=True,
                )
            for _ in range(2):
                await store.record_stickers(
                    "10001",
                    [{"key": "22222222222222222222222222222222", "url": blue_src, "is_meme": True}],
                    msg_date=day2,
                    await_download=True,
                )
            await store.flush_all()

            # 查询 day2（今日）时，day2 的 blue 排第 1，不足 limit 时用近期 day1 的 red 补足
            top_day2 = await store.get_top_stickers("10001", target_dates=["2026-12-30"], limit=4)
            self.assertEqual([item["key"] for item in top_day2], [
                "22222222222222222222222222222222",
                "11111111111111111111111111111111",
            ])
            self.assertTrue(top_day2[0]["in_target"])
            self.assertFalse(top_day2[1]["in_target"])
            self.assertTrue(top_day2[0]["data_uri"].startswith("data:image/"))

            # 查询 day1（昨日榜）时，day1 高频的 red (count=4) 排第 1
            top_day1 = await store.get_top_stickers("10001", target_dates=["2026-12-29"], limit=1)
            self.assertEqual(len(top_day1), 1)
            self.assertEqual(top_day1[0]["key"], "11111111111111111111111111111111")
            self.assertEqual(top_day1[0]["count"], 4)

    async def test_scrapbook_theme_renders_torn_rotated_stickers_and_switches_day_night(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            store = stickers_mod.StickerStatsStore(Path(tmpdir))
            for idx, b64 in enumerate((TINY_RED_PNG_B64, TINY_BLUE_PNG_B64), start=1):
                key = f"{str(idx) * 32}"
                for _ in range(5 - idx):
                    await store.record_stickers(
                        "88888",
                        [{"key": key, "url": f"data:image/png;base64,{b64}", "is_meme": True}],
                        msg_date=date(2026, 12, 30),
                        await_download=True,
                    )

            fake_dm = SimpleNamespace(
                get_top_group_stickers=lambda gid, target_dates=None, limit=6: store.get_top_stickers(
                    gid, target_dates=target_dates, limit=limit
                )
            )
            self.generator.set_data_manager(fake_dm)

            users = [
                images.UserData("101", "手账达人 <Alice>", 58, llm_title="贴纸收藏家", llm_title_color="#F26A55"),
                images.UserData("102", "摸鱼选手", 31),
            ]
            for u in users:
                u.display_title = u.llm_title
                u.display_title_color = u.llm_title_color
            group = images.GroupInfo(group_id="88888", group_name="快乐手账群")

            self.config.auto_theme_switch = True
            for base_theme in ("scrapbook", "scrapbook_dark"):
                self.config.theme = base_theme
                for hour, expected_cls in ((11, "day"), (21, "night")):
                    with patch.object(images, "datetime") as clock:
                        clock.now.return_value = datetime(2026, 12, 30, hour, 30)
                        rank_html = await self.generator._generate_html(
                            users, group, "[2026年12月30日]发言榜单", "101"
                        )
                        card_html = await self.generator.build_personal_stats_html(
                            {
                                "group_id": "88888",
                                "nickname": users[0].nickname,
                                "user_id": "101",
                                "total": 58,
                                "rank": 1,
                                "daily": 18,
                                "yesterday": 10,
                                "weekly": 40,
                                "monthly": 58,
                                "active_days": 9,
                                "llm_title": "贴纸收藏家",
                                "llm_color": "#F26A55",
                            }
                        )
                        self.assertIn(f'class="{expected_cls}"', rank_html)
                        self.assertIn(f'class="{expected_cls}"', card_html)
                        self.assertIn('class="sticker-scrap"', rank_html)
                        self.assertIn('id="sticker-matte-day"', rank_html)
                        self.assertIn('id="sticker-matte-night"', rank_html)
                        self.assertRegex(rank_html, r'class="cut-(?:trapezoid|missing|perfect)')
                        self.assertNotIn('class="sticker-paper', rank_html)
                        self.assertNotIn("scrap-tear-1", rank_html)
                        self.assertIn('class="ruled-sheet"', rank_html)
                        self.assertIn('class="ink-row', rank_html)
                        self.assertIn('class="highlighter-title"', rank_html)
                        self.assertIn("NotebookJasonHand", rank_html)
                        self.assertIn("由 AstrBot 群发言统计插件生成", rank_html)
                        self.assertNotIn("页内贴有热门表情包", rank_html)
                        self.assertNotIn("memo-card", rank_html)
                        self.assertIn('class="washi-tape"', rank_html)
                        self.assertNotIn('class="sticker-wear"', rank_html)
                        self.assertNotIn("dotted var(--leader)", rank_html)
                        self.assertNotIn("dotted var(--leader)", card_html)
                        self.assertIn("transform: rotate(", rank_html)
                        self.assertIn("手账达人 &lt;Alice&gt;", rank_html)
                        self.assertIn("贴纸收藏家", rank_html)
                        self.assertIn('id="inspect-root"', card_html)

    async def test_geek_theme_renders_structured_telemetry_and_dark_default(self):
        users = [
            images.UserData("201", "Root <0x01>", 128, display_trend_label="相比昨天增长42%", display_trend_type="up"),
            images.UserData("202", "Kernel", 64, display_trend_label="相比昨天持平", display_trend_type="flat"),
        ]
        users[0].display_title = "架构主宰"
        users[0].display_title_color = "#22D3EE"
        group = images.GroupInfo(group_id="65535", group_name="极客实验室")

        # 手动选择 geek 默认深色，选择 geek_light 为浅色
        self.config.auto_theme_switch = False
        for theme, expected_cls in (("geek", "dark"), ("geek_light", "light")):
            self.config.theme = theme
            rank_html = await self.generator._generate_html(
                users, group, "[2026年12月30日]发言榜单", "201"
            )
            card_html = await self.generator.build_personal_stats_html(
                {
                    "nickname": users[0].nickname,
                    "user_id": "201",
                    "total": 128,
                    "rank": 1,
                    "daily": 32,
                    "yesterday": 22,
                    "weekly": 96,
                    "monthly": 128,
                    "active_days": 16,
                    "percentage": "66.7",
                    "llm_title": "架构主宰",
                    "llm_color": "#22D3EE",
                }
            )
            self.assertIn(f'class="{expected_cls}"', rank_html)
            self.assertIn(f'class="{expected_cls}"', card_html)
            self.assertIn("SYS.TELEMETRY // MSG_RANK_MATRIX", rank_html)
            self.assertIn("01 // TOTAL_VOLUME", rank_html)
            self.assertIn("SHARE_RATIO", rank_html)
            self.assertIn("Root &lt;0x01&gt;", rank_html)
            self.assertIn("架构主宰", rank_html)
            self.assertIn("max-width: 890px", rank_html)
            self.assertIn("msgstats", rank_html)
            self.assertIn("GeekChakraPetch", rank_html)
            self.assertIn("GeekGlowSansSC", rank_html)
            self.assertNotIn("MessageStatsCustomFont", rank_html)
            self.assertIn("CUMULATIVE_OUTPUT", card_html)
            self.assertIn('id="inspect-root"', card_html)

        # 开启 auto_theme_switch 时：白天切到 geek_light，夜晚切到 geek
        self.config.auto_theme_switch = True
        self.config.theme = "geek"
        with patch.object(images, "datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 30, 10, 0)
            self.assertEqual(self.generator._resolve_current_theme(), "geek_light")
            clock.now.return_value = datetime(2026, 12, 30, 22, 0)
            self.assertEqual(self.generator._resolve_current_theme(), "geek")

    def test_schema_includes_new_themes(self):
        schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
        options = schema["theme"]["options"]
        for expected in ("default", "scrapbook", "scrapbook_dark", "geek", "geek_light"):
            self.assertIn(expected, options)
        self.assertEqual(schema["theme"]["default"], "default")
        self.assertEqual(schema["theme"]["labels"][0], "默认模板（经典浅色）")

    async def test_default_theme_uses_classic_rank_template(self):
        users = [
            images.UserData("301", "经典用户", 42, display_trend_label="相比上周增长42% · 名次上升3位", display_trend_type="up"),
        ]
        group = images.GroupInfo(group_id="10086", group_name="测试经典群")

        self.config.auto_theme_switch = False
        self.config.theme = "default"
        _, template_path = self.generator._resolve_rank_template()
        self.assertEqual(template_path.name, "rank_template.html")
        html = await self.generator._generate_html(users, group, "总发言排行榜", "301")
        self.assertIn('class="rank-card"', html)
        self.assertIn("经典用户", html)

        # 确认 cartoon_light 仍独立映射到卡通浅色模板
        self.config.theme = "cartoon_light"
        _, cartoon_path = self.generator._resolve_rank_template()
        self.assertEqual(cartoon_path.name, "rank_template_cartoon_light.html")

        # 确认 default 开启自动昼夜切换时：白天保持 default，夜晚切至 liquid_glass_dark
        self.config.auto_theme_switch = True
        self.config.theme = "default"
        with patch.object(images, "datetime") as clock:
            clock.now.return_value = datetime(2026, 12, 30, 10, 0)
            self.assertEqual(self.generator._resolve_current_theme(), "default")
            clock.now.return_value = datetime(2026, 12, 30, 22, 0)
            self.assertEqual(self.generator._resolve_current_theme(), "liquid_glass_dark")


if __name__ == "__main__":
    unittest.main()
