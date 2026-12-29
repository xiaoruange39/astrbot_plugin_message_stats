import asyncio
import importlib.util
import json
import re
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


def _load_style_modules():
    _ensure_astrbot_stub()
    pkg_name = "ms_style_test_pkg"
    if pkg_name not in sys.modules:
        pkg = ModuleType(pkg_name)
        pkg.__path__ = [str(REPO_ROOT)]
        sys.modules[pkg_name] = pkg
        utils_pkg = ModuleType(f"{pkg_name}.utils")
        utils_pkg.__path__ = [str(UTILS_DIR)]
        sys.modules[f"{pkg_name}.utils"] = utils_pkg

    loaded = {}
    for mod_name in (
        "group_id_utils",
        "models",
        "qq_title_helper",
        "llm_analyzer",
    ):
        full = f"{pkg_name}.utils.{mod_name}"
        spec = importlib.util.spec_from_file_location(
            full, UTILS_DIR / f"{mod_name}.py"
        )
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        sys.modules[full] = module
        spec.loader.exec_module(module)
        loaded[mod_name] = module
    return (
        pkg_name,
        loaded["models"],
        loaded["qq_title_helper"],
        loaded["llm_analyzer"],
    )


PKG_NAME, models, qq_title_helper, llm_analyzer = _load_style_modules()


class TitleStylePromptQualityTests(unittest.TestCase):
    def test_all_preset_prompts_exist_and_are_distinct(self):
        expected_presets = (
            "default",
            "abstract",
            "literary",
            "xianxia",
            "chuuni",
            "cyber",
            "workplace",
        )
        for style_key in expected_presets:
            self.assertIn(style_key, llm_analyzer.TITLE_STYLE_PROMPTS)
            prompt = llm_analyzer.TITLE_STYLE_PROMPTS[style_key]
            self.assertIn('"titles"', prompt)
            self.assertIn("6 个汉字", prompt)
            # 每个预设都必须包含至少 5 个合法的 #RRGGBB 推荐色值
            hex_colors = re.findall(r"#[0-9A-Fa-f]{6}", prompt)
            self.assertGreaterEqual(
                len(set(hex_colors)),
                5,
                msg=f"风格 {style_key} 缺少足够的推荐配色",
            )

        # 确保 7 套预设提示词内容互不相同
        unique_prompts = set(llm_analyzer.TITLE_STYLE_PROMPTS.values())
        self.assertEqual(len(unique_prompts), len(expected_presets))

    def test_every_example_title_in_prompts_fits_qq_special_title_limit(self):
        # 提取每套提示词中所有「示例头衔」，确保 100% 符合 2~6 字且下发 QQ 群专属头衔零截断
        for style_key, prompt in llm_analyzer.TITLE_STYLE_PROMPTS.items():
            examples = re.findall(r"「([^」]+)」", prompt)
            self.assertGreaterEqual(
                len(examples),
                10,
                msg=f"风格 {style_key} 参考语感示例过少",
            )
            for ex in examples:
                self.assertGreaterEqual(len(ex), 2, msg=f"{style_key}: {ex}")
                self.assertLessEqual(len(ex), 6, msg=f"{style_key} 示例超长: {ex}")
                normalized = qq_title_helper.normalize_qq_special_title(ex)
                self.assertEqual(
                    normalized,
                    ex,
                    msg=f"{style_key} 示例「{ex}」超出 QQ 专属头衔字节/宽度上限，被截断为「{normalized}」",
                )

    def test_schema_and_i18n_consistency(self):
        schema_path = REPO_ROOT / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8-sig"))

        self.assertIn("llm_title_style", schema)
        style_schema = schema["llm_title_style"]
        self.assertEqual(style_schema["type"], "string")
        self.assertEqual(style_schema["default"], "default")
        self.assertEqual(
            tuple(style_schema["options"]),
            llm_analyzer.TITLE_STYLE_OPTIONS,
        )
        self.assertEqual(len(style_schema["labels"]), len(style_schema["options"]))
        self.assertEqual(len(style_schema["subtitles"]), len(style_schema["options"]))

        # WebUI 默认持久化的 llm_system_prompt 文本必须被识别为内置模板，不能阻碍切换风格
        schema_default_prompt = schema["llm_system_prompt"]["default"].strip()
        self.assertIn(schema_default_prompt, llm_analyzer._BUILTIN_PROMPT_TEXTS)

        for locale in ("zh-CN.json", "en-US.json", "ru-RU.json"):
            i18n_path = REPO_ROOT / ".astrbot-plugin" / "i18n" / locale
            data = json.loads(i18n_path.read_text(encoding="utf-8-sig"))
            self.assertIn("llm_title_style", data["config"])
            self.assertTrue(data["config"]["llm_title_style"]["description"])
            self.assertTrue(data["config"]["llm_title_style"]["hint"])
            self.assertIn("timer_tasks", data["config"])
            self.assertTrue(data["config"]["timer_tasks"]["description"])
            self.assertTrue(data["config"]["timer_tasks"]["hint"])

        # 校验融合后的统一群组独立配置与定时任务 template_list schema
        self.assertIn("timer_tasks", schema)
        grp_schema = schema["timer_tasks"]
        self.assertEqual(grp_schema["type"], "template_list")
        for tpl_key in ("rank_push", "all_groups_rule", "group_override"):
            self.assertIn(tpl_key, grp_schema["templates"])
            tpl_items = grp_schema["templates"][tpl_key]["items"]
            self.assertEqual(
                tuple(tpl_items["title_style"]["options"]),
                ("follow_global",) + llm_analyzer.TITLE_STYLE_OPTIONS,
            )
            self.assertIn("target_groups", tpl_items)
            self.assertEqual(tpl_items["target_groups"].get("_special"), "umo")
            self.assertIn("custom_prompt", tpl_items)


class TitleStyleResolutionTests(unittest.TestCase):
    def test_aliases_and_priority_rules(self):
        # 中文别名兼容
        self.assertEqual(llm_analyzer.normalize_title_style("抽象"), "abstract")
        self.assertEqual(llm_analyzer.normalize_title_style("抽象发癫"), "abstract")
        self.assertEqual(llm_analyzer.normalize_title_style("文艺"), "literary")
        self.assertEqual(llm_analyzer.normalize_title_style("文艺诗意"), "literary")
        self.assertEqual(llm_analyzer.normalize_title_style("修仙"), "xianxia")
        self.assertEqual(llm_analyzer.normalize_title_style("中二"), "chuuni")
        self.assertEqual(llm_analyzer.normalize_title_style("赛博"), "cyber")
        self.assertEqual(llm_analyzer.normalize_title_style("打工人"), "workplace")
        self.assertEqual(llm_analyzer.normalize_title_style("自定义"), "custom")
        self.assertEqual(llm_analyzer.normalize_title_style("unknown_xyz"), "default")

        # WebUI 已保存了旧版默认提示词时，切换为抽象/文艺风格应立即使用对应风格提示词
        self.assertEqual(
            llm_analyzer.resolve_llm_system_prompt(
                "abstract", llm_analyzer.LEGACY_DEFAULT_SYSTEM_PROMPT
            ),
            llm_analyzer.ABSTRACT_SYSTEM_PROMPT,
        )
        self.assertEqual(
            llm_analyzer.resolve_llm_system_prompt(
                "文艺", llm_analyzer.DEFAULT_SYSTEM_PROMPT
            ),
            llm_analyzer.LITERARY_SYSTEM_PROMPT,
        )

        # 老用户在 default 风格下手动改过自定义提示词：保持向后兼容
        bespoke = "请全部用猫咪品种给群成员起不超过5个字的头衔"
        self.assertEqual(
            llm_analyzer.resolve_llm_system_prompt("default", bespoke),
            bespoke,
        )
        self.assertTrue(
            llm_analyzer.get_llm_style_signature("default", bespoke).startswith(
                "custom:"
            )
        )

        # custom 模式：有自定义用自定义，空则兜底默认
        self.assertEqual(
            llm_analyzer.resolve_llm_system_prompt("custom", bespoke),
            bespoke,
        )
        self.assertEqual(
            llm_analyzer.resolve_llm_system_prompt("custom", "   "),
            llm_analyzer.DEFAULT_SYSTEM_PROMPT,
        )

    def test_models_roundtrip_for_plugin_config_and_user_data(self):
        cfg = models.PluginConfig.from_dict({"llm_title_style": "literary"})
        self.assertEqual(cfg.llm_title_style, "literary")
        self.assertEqual(cfg.to_dict()["llm_title_style"], "literary")

        u = models.UserData(user_id="1001", nickname="林深见鹿")
        u.add_message(models.MessageDate(2026, 12, 29))
        u.llm_title = "星河长明灯"
        u.llm_title_color = "#4A7C9B"
        u.llm_title_message_count = 1
        u.llm_title_style = "literary"

        restored = models.UserData.from_dict(u.to_dict())
        self.assertEqual(restored.llm_title, "星河长明灯")
        self.assertEqual(restored.llm_title_style, "literary")


class LLMAnalyzerStyleExecutionTests(unittest.TestCase):
    def _build_sample_users(self):
        today = models.MessageDate.from_date(date.today())
        yesterday = models.MessageDate.from_date(date.today() - timedelta(days=1))

        top_user = models.UserData(user_id="100001", nickname="阿哲")
        for _ in range(60):
            top_user.add_message(today, is_sticker=False)
        for _ in range(40):
            top_user.add_message(yesterday, is_sticker=False)

        sticker_user = models.UserData(user_id="100002", nickname="图图")
        for _ in range(34):
            sticker_user.add_message(today, is_sticker=True)
        for _ in range(6):
            sticker_user.add_message(today, is_sticker=False)

        quiet_user = models.UserData(user_id="100003", nickname="云归处")
        quiet_user.add_message(yesterday, is_sticker=False)
        quiet_user.add_message(yesterday, is_sticker=False)

        return [top_user, sticker_user, quiet_user]

    def test_analyze_users_passes_style_prompt_and_enriched_stats(self):
        users = self._build_sample_users()

        captured_calls = []

        async def _fake_llm_generate(**kwargs):
            captured_calls.append(kwargs)
            sys_prompt = kwargs["system_prompt"]
            if "【抽象发癫风】" in sys_prompt:
                text = """```json
{
  "titles": {
    "100001": {"title": "先天水群圣体", "color": "#F43F5E"},
    "100002": {"title": "斗图军火商", "color": "#8B5CF6"},
    "100003": {"title": "赛博兵马俑", "color": "#06B6D4"}
  }
}
```"""
            elif "【文艺诗意风】" in sys_prompt:
                text = """```json
{
  "titles": {
    "100001": {"title": "星河长明灯", "color": "#4A7C9B"},
    "100002": {"title": "藏言入画人", "color": "#2A9D8F"},
    "100003": {"title": "偶寄人间雪", "color": "#7C6AE6"}
  }
}
```"""
            else:
                raise AssertionError("Unexpected system prompt")
            return SimpleNamespace(
                completion_text=text,
                usage=SimpleNamespace(total=120, input=80, output=40),
            )

        fake_context = SimpleNamespace(llm_generate=_fake_llm_generate)

        # 1) 测试抽象风格
        abstract_analyzer = llm_analyzer.LLMAnalyzer(
            context=fake_context,
            system_prompt=llm_analyzer.LEGACY_DEFAULT_SYSTEM_PROMPT,
            title_style="abstract",
        )
        abstract_titles, usage = asyncio.run(
            abstract_analyzer.analyze_users(users, group_name="快乐水友群")
        )
        self.assertEqual(usage["total_tokens"], 120)
        self.assertEqual(abstract_titles["100001"]["title"], "先天水群圣体")
        self.assertEqual(abstract_titles["100002"]["title"], "斗图军火商")
        self.assertEqual(abstract_titles["100003"]["title"], "赛博兵马俑")

        # 校验发送给 LLM 的用户数据描述包含今日发言与表情包占比
        sent_user_prompt = captured_calls[0]["prompt"]
        self.assertIn("- 今日发言：60 次", sent_user_prompt)
        self.assertIn("- 表情包/贴图：34 次（占其发言 85.0%）", sent_user_prompt)

        # 2) 测试文艺风格
        literary_analyzer = llm_analyzer.LLMAnalyzer(
            context=fake_context,
            system_prompt=llm_analyzer.LEGACY_DEFAULT_SYSTEM_PROMPT,
            title_style="literary",
        )
        literary_titles, _ = asyncio.run(
            literary_analyzer.analyze_users(users, group_name="晚风读书会")
        )
        self.assertEqual(literary_titles["100001"]["title"], "星河长明灯")
        self.assertEqual(literary_titles["100002"]["title"], "藏言入画人")
        self.assertEqual(literary_titles["100003"]["title"], "偶寄人间雪")


class StyleSwitchRefreshAndQQSyncTests(unittest.TestCase):
    def test_switching_style_automatically_refreshes_titles_and_syncs_to_qq(self):
        def _import_sub(mod_name):
            full = f"{PKG_NAME}.utils.{mod_name}"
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

        onebot_calls = []

        async def _call_action(action: str, **params):
            onebot_calls.append((action, params))
            if action == "get_login_info":
                return {"user_id": 999999, "nickname": "OwnerBot"}
            if action == "get_group_member_info":
                return {"group_id": params["group_id"], "user_id": params["user_id"], "role": "owner"}
            if action == "set_group_special_title":
                return {}
            raise AssertionError(f"Unexpected action: {action}")

        client = SimpleNamespace(api=SimpleNamespace(call_action=_call_action))
        adapter = SimpleNamespace(
            meta=lambda: SimpleNamespace(name="aiocqhttp", id="napcat_main"),
            get_client=lambda: client,
        )

        llm_styles_seen = []

        async def _fake_llm_generate(**kwargs):
            sys_prompt = kwargs["system_prompt"]
            if "【趣味综合风】" in sys_prompt:
                llm_styles_seen.append("default")
                payload = {"titles": {"2842560832": {"title": "镇群话事人", "color": "#EF4444"}}}
            elif "【文艺诗意风】" in sys_prompt:
                llm_styles_seen.append("literary")
                payload = {"titles": {"2842560832": {"title": "星河长明灯", "color": "#4A7C9B"}}}
            elif "【抽象发癫风】" in sys_prompt:
                llm_styles_seen.append("abstract")
                payload = {"titles": {"2842560832": {"title": "先天水群圣体", "color": "#F43F5E"}}}
            else:
                raise AssertionError("Unknown style prompt")
            return SimpleNamespace(
                completion_text=json.dumps(payload, ensure_ascii=False),
                usage=SimpleNamespace(total=50, input=30, output=20),
            )

        context = SimpleNamespace(
            get_platform_inst=lambda pid: adapter if pid == "napcat_main" else None,
            platform_manager=SimpleNamespace(get_insts=lambda: [adapter], platform_insts=[adapter]),
            llm_generate=_fake_llm_generate,
            send_message=AsyncMock(return_value=True),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            dm = dm_mod.DataManager(tmpdir)
            asyncio.run(dm.initialize())

            today = models.MessageDate.from_date(date.today())
            user = models.UserData(user_id="2842560832", nickname="测试群友")
            for _ in range(10):
                user.add_message(today)
            asyncio.run(dm.save_group_data("1081839722", [user]))

            fake_img = Path(tmpdir) / "rank.png"
            img_gen = SimpleNamespace(
                generate_rank_image=AsyncMock(side_effect=lambda *a, **kw: (fake_img.write_bytes(b"PNG"), str(fake_img))[1])
            )
            umo_map = {"1081839722": "napcat_main:GroupMessage:1081839722"}
            tm = tm_mod.TimerManager(dm, img_gen, context=context, group_unified_msg_origins=umo_map)

            try:
                # 阶段1：默认趣味风格生成头衔并下发群头衔
                cfg_default = models.PluginConfig.from_dict(
                    {
                        "llm_enabled": True,
                        "llm_title_style": "default",
                        "llm_system_prompt": llm_analyzer.LEGACY_DEFAULT_SYSTEM_PROMPT,
                        "llm_sync_qq_title": True,
                        "timer_rank_type": "daily",
                    }
                )
                self.assertTrue(asyncio.run(tm._push_to_group("1081839722", cfg_default, "daily")))
                self.assertEqual(llm_styles_seen, ["default"])

                # 再次以相同 default 风格推送（无新发言阈值切换）：应直接复用持久化头衔，不重复消耗 LLM Token
                self.assertTrue(asyncio.run(tm._push_to_group("1081839722", cfg_default, "daily")))
                self.assertEqual(llm_styles_seen, ["default"])

                # 阶段2：在设置中将风格切换为「文艺诗意」(literary) -> 自动重新生成文艺风头衔并同步给群友
                cfg_literary = models.PluginConfig.from_dict(
                    {
                        "llm_enabled": True,
                        "llm_title_style": "literary",
                        "llm_system_prompt": llm_analyzer.LEGACY_DEFAULT_SYSTEM_PROMPT,
                        "llm_sync_qq_title": True,
                        "timer_rank_type": "daily",
                    }
                )
                self.assertTrue(asyncio.run(tm._push_to_group("1081839722", cfg_literary, "daily")))
                self.assertEqual(llm_styles_seen, ["default", "literary"])

                # 阶段3：再切换为「抽象发癫」(abstract) -> 自动重新生成抽象风头衔并同步给群友
                cfg_abstract = models.PluginConfig.from_dict(
                    {
                        "llm_enabled": True,
                        "llm_title_style": "abstract",
                        "llm_system_prompt": llm_analyzer.LEGACY_DEFAULT_SYSTEM_PROMPT,
                        "llm_sync_qq_title": True,
                        "timer_rank_type": "daily",
                    }
                )
                self.assertTrue(asyncio.run(tm._push_to_group("1081839722", cfg_abstract, "daily")))
                self.assertEqual(llm_styles_seen, ["default", "literary", "abstract"])

                synced_titles = [
                    p["special_title"]
                    for act, p in onebot_calls
                    if act == "set_group_special_title"
                ]
                self.assertEqual(
                    synced_titles,
                    ["镇群话事人", "星河长明灯", "先天水群圣体"],
                )
            finally:
                asyncio.run(tm.stop_timer())
                asyncio.run(dm.flush_all())


class PerGroupTitleStyleTests(unittest.TestCase):
    def test_per_group_resolution_umo_matching_and_command_mutation(self):
        cfg = models.PluginConfig.from_dict(
            {
                "llm_enabled": True,
                "llm_title_style": "xianxia",
                "llm_system_prompt": "全局兜底自定义提示词",
                "llm_group_title_styles": [
                    {
                        "__template_key": "group_style",
                        "enabled": True,
                        "target_groups": ["1081839722", "111222333"],
                        "title_style": "literary",
                        "custom_prompt": "",
                    },
                    {
                        "__template_key": "group_style",
                        "enabled": True,
                        "target_groups": ["Amy:GroupMessage:123180736"],
                        "title_style": "abstract",
                        "custom_prompt": "",
                    },
                    {
                        "__template_key": "group_style",
                        "enabled": True,
                        "target_groups": ["555666777"],
                        "title_style": "custom",
                        "custom_prompt": "猫娘喵喵专属群提示词",
                    },
                    {
                        "__template_key": "group_style",
                        "enabled": True,
                        "target_groups": ["888999000"],
                        "title_style": "default",
                        "custom_prompt": "",
                    },
                    {
                        "__template_key": "group_style",
                        "enabled": False,
                        "target_groups": ["1081839722"],
                        "title_style": "cyber",
                        "custom_prompt": "",
                    },
                ],
            }
        )

        # 1) 1081839722：禁用的 cyber 规则不生效，命中启用的 literary 规则
        st1, pr1 = cfg.resolve_group_llm_prompt_config("1081839722")
        self.assertEqual(
            llm_analyzer.resolve_llm_system_prompt(st1, pr1),
            llm_analyzer.LITERARY_SYSTEM_PROMPT,
        )

        # 2) 123180736：即使规则里写的是 UMO，传纯群号也能双向匹配命中 abstract
        st2, pr2 = cfg.resolve_group_llm_prompt_config("123180736")
        self.assertEqual(
            llm_analyzer.resolve_llm_system_prompt(st2, pr2),
            llm_analyzer.ABSTRACT_SYSTEM_PROMPT,
        )

        # 3) 555666777：群独立自定义提示词
        st3, pr3 = cfg.resolve_group_llm_prompt_config("555666777")
        self.assertEqual(
            llm_analyzer.resolve_llm_system_prompt(st3, pr3),
            "猫娘喵喵专属群提示词",
        )

        # 4) 888999000：群独立强制指定 default 趣味综合，不被全局自定义提示词污染
        st4, pr4 = cfg.resolve_group_llm_prompt_config("888999000")
        self.assertEqual(
            llm_analyzer.resolve_llm_system_prompt(st4, pr4),
            llm_analyzer.DEFAULT_SYSTEM_PROMPT,
        )

        # 5) 未配置群组 999999999：回退全局默认风格 xianxia
        st5, pr5 = cfg.resolve_group_llm_prompt_config("999999999")
        self.assertEqual(
            llm_analyzer.resolve_llm_system_prompt(st5, pr5),
            llm_analyzer.XIANXIA_SYSTEM_PROMPT,
        )

        # 6) 模拟群内命令 set_group_title_style 修改和重置
        self.assertIsNone(llm_analyzer.parse_title_style_input("不存在的风格"))
        self.assertEqual(llm_analyzer.parse_title_style_input("赛博"), "cyber")

        # 把 1081839722 改设为 cyber，不影响同规则里的 111222333（仍保持 literary）
        cfg.set_group_title_style("1081839722", "cyber")
        self.assertEqual(cfg.resolve_group_llm_prompt_config("1081839722")[0], "cyber")
        self.assertEqual(cfg.resolve_group_llm_prompt_config("111222333")[0], "literary")

        # 重置 123180736（跟随全局）后应回退到全局 xianxia
        cfg.set_group_title_style("123180736", None, "Amy:GroupMessage:123180736")
        self.assertEqual(cfg.resolve_group_llm_prompt_config("123180736")[0], "xianxia")

        # 序列化与反序列化保持完整
        roundtripped = models.PluginConfig.from_dict(cfg.to_dict())
        self.assertEqual(roundtripped.resolve_group_llm_prompt_config("1081839722")[0], "cyber")
        self.assertEqual(roundtripped.resolve_group_llm_prompt_config("111222333")[0], "literary")

    def test_timer_manager_pushes_different_styles_per_group(self):
        def _import_sub(mod_name):
            full = f"{PKG_NAME}.utils.{mod_name}"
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

        group_prompt_style_log = {}

        async def _fake_llm_generate(**kwargs):
            sys_prompt = kwargs["system_prompt"]
            user_prompt = kwargs["prompt"]
            if "阿比多斯" in user_prompt:
                gid = "1081839722"
            else:
                gid = "123180736"

            if "【文艺诗意风】" in sys_prompt:
                group_prompt_style_log[gid] = "literary"
                title = "星河长明灯"
            elif "【抽象发癫风】" in sys_prompt:
                group_prompt_style_log[gid] = "abstract"
                title = "先天水群圣体"
            else:
                group_prompt_style_log[gid] = "other"
                title = "镇群话事人"

            return SimpleNamespace(
                completion_text=json.dumps(
                    {"titles": {"2388054680": {"title": title, "color": "#4A7C9B"}}},
                    ensure_ascii=False,
                ),
                usage=SimpleNamespace(total=40, input=25, output=15),
            )

        context = SimpleNamespace(
            llm_generate=_fake_llm_generate,
            send_message=AsyncMock(return_value=True),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            dm = dm_mod.DataManager(tmpdir)
            asyncio.run(dm.initialize())

            today = models.MessageDate.from_date(date.today())
            for gid, gname in (("1081839722", "阿比多斯"), ("123180736", "闲聊群")):
                u = models.UserData(user_id="2388054680", nickname="艾米")
                u.add_message(today)
                asyncio.run(dm.save_group_data(gid, [u], group_name=gname))

            fake_img = Path(tmpdir) / "rank.png"
            img_gen = SimpleNamespace(
                generate_rank_image=AsyncMock(
                    side_effect=lambda *a, **kw: (fake_img.write_bytes(b"PNG"), str(fake_img))[1]
                )
            )
            tm = tm_mod.TimerManager(
                dm,
                img_gen,
                context=context,
                group_unified_msg_origins={
                    "1081839722": "Amy:GroupMessage:1081839722",
                    "123180736": "Amy:GroupMessage:123180736",
                },
            )

            try:
                cfg = models.PluginConfig.from_dict(
                    {
                        "llm_enabled": True,
                        "llm_title_style": "default",
                        "timer_rank_type": "daily",
                        "llm_group_title_styles": [
                            {
                                "enabled": True,
                                "target_groups": ["1081839722"],
                                "title_style": "literary",
                            },
                            {
                                "enabled": True,
                                "target_groups": ["123180736"],
                                "title_style": "abstract",
                            },
                        ],
                    }
                )
                self.assertTrue(asyncio.run(tm._push_to_group("1081839722", cfg, "daily")))
                self.assertTrue(asyncio.run(tm._push_to_group("123180736", cfg, "daily")))

                self.assertEqual(
                    group_prompt_style_log,
                    {"1081839722": "literary", "123180736": "abstract"},
                )
                g1_user = asyncio.run(dm.get_group_data("1081839722"))[0]
                g2_user = asyncio.run(dm.get_group_data("123180736"))[0]
                self.assertEqual(g1_user.llm_title, "星河长明灯")
                self.assertEqual(g1_user.llm_title_style, "literary")
                self.assertEqual(g2_user.llm_title, "先天水群圣体")
                self.assertEqual(g2_user.llm_title_style, "abstract")
            finally:
                asyncio.run(tm.stop_timer())
                asyncio.run(dm.flush_all())


if __name__ == "__main__":
    unittest.main()
