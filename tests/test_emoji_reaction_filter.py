import importlib.util
import json
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace


REPO_ROOT = Path(__file__).parents[1]
UTILS_DIR = REPO_ROOT / "utils"


def _load_event_snapshot():
    spec = importlib.util.spec_from_file_location(
        "test_event_snapshot_mod", UTILS_DIR / "event_snapshot.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _load_models():
    prev_astrbot = sys.modules.get("astrbot")
    prev_api = sys.modules.get("astrbot.api")
    added_stub = False
    try:
        try:
            import astrbot.api  # noqa: F401
        except ImportError:
            astrbot = ModuleType("astrbot")
            api = ModuleType("astrbot.api")
            api.logger = SimpleNamespace(
                debug=lambda *a, **kw: None,
                info=lambda *a, **kw: None,
                warning=lambda *a, **kw: None,
                error=lambda *a, **kw: None,
            )
            astrbot.api = api
            sys.modules["astrbot"] = astrbot
            sys.modules["astrbot.api"] = api
            added_stub = True

        spec = importlib.util.spec_from_file_location(
            "test_models_mod", UTILS_DIR / "models.py"
        )
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        return module
    finally:
        if added_stub:
            if prev_astrbot is None:
                sys.modules.pop("astrbot", None)
            else:
                sys.modules["astrbot"] = prev_astrbot
            if prev_api is None:
                sys.modules.pop("astrbot.api", None)
            else:
                sys.modules["astrbot.api"] = prev_api


event_snapshot = _load_event_snapshot()
models = _load_models()


def _make_onebot_event(raw_message):
    return SimpleNamespace(
        message_obj=SimpleNamespace(raw_message=raw_message),
    )


class EmojiReactionFilterTests(unittest.TestCase):
    def test_napcat_emoji_like_add_respects_config(self):
        event = _make_onebot_event(
            {
                "post_type": "notice",
                "notice_type": "group_msg_emoji_like",
                "group_id": 950532035,
                "user_id": 2842560832,
                "message_id": 12345,
                "likes": [{"emoji_id": "128077", "count": 1}],
                "is_add": True,
            }
        )

        self.assertTrue(event_snapshot.is_emoji_reaction_event(event))
        self.assertFalse(event_snapshot.is_emoji_reaction_removal(event))
        self.assertTrue(
            event_snapshot.should_skip_emoji_reaction_event(
                event, count_emoji_reactions=False
            )
        )
        self.assertFalse(
            event_snapshot.should_skip_emoji_reaction_event(
                event, count_emoji_reactions=True
            )
        )

    def test_napcat_emoji_like_remove_is_always_skipped(self):
        event = _make_onebot_event(
            {
                "post_type": "notice",
                "notice_type": "group_msg_emoji_like",
                "group_id": 950532035,
                "user_id": 2842560832,
                "message_id": 12345,
                "likes": [{"emoji_id": "128077", "count": 1}],
                "is_add": False,
            }
        )

        self.assertTrue(event_snapshot.is_emoji_reaction_event(event))
        self.assertTrue(event_snapshot.is_emoji_reaction_removal(event))
        self.assertTrue(
            event_snapshot.should_skip_emoji_reaction_event(
                event, count_emoji_reactions=False
            )
        )
        self.assertTrue(
            event_snapshot.should_skip_emoji_reaction_event(
                event, count_emoji_reactions=True
            )
        )

    def test_lagrange_reaction_add_and_remove(self):
        add_event = _make_onebot_event(
            {
                "post_type": "notice",
                "notice_type": "reaction",
                "sub_type": "add",
                "group_id": 950532035,
                "user_id": 2842560832,
                "is_set": True,
            }
        )
        remove_event = _make_onebot_event(
            {
                "post_type": "notice",
                "notice_type": "reaction",
                "sub_type": "remove",
                "group_id": 950532035,
                "user_id": 2842560832,
                "is_set": False,
            }
        )

        self.assertTrue(event_snapshot.is_emoji_reaction_event(add_event))
        self.assertTrue(
            event_snapshot.should_skip_emoji_reaction_event(
                add_event, count_emoji_reactions=False
            )
        )
        self.assertFalse(
            event_snapshot.should_skip_emoji_reaction_event(
                add_event, count_emoji_reactions=True
            )
        )

        self.assertTrue(event_snapshot.is_emoji_reaction_event(remove_event))
        self.assertTrue(event_snapshot.is_emoji_reaction_removal(remove_event))
        self.assertTrue(
            event_snapshot.should_skip_emoji_reaction_event(
                remove_event, count_emoji_reactions=True
            )
        )

    def test_normal_messages_and_poke_are_not_filtered(self):
        normal_msg = _make_onebot_event(
            {
                "post_type": "message",
                "message_type": "group",
                "raw_message": "[CQ:face,id=178] hello",
            }
        )
        poke_notice = _make_onebot_event(
            {
                "post_type": "notice",
                "notice_type": "notify",
                "sub_type": "poke",
                "group_id": 950532035,
                "user_id": 2842560832,
                "target_id": 2110607368,
            }
        )

        for ev in (normal_msg, poke_notice):
            self.assertFalse(event_snapshot.is_emoji_reaction_event(ev))
            self.assertFalse(
                event_snapshot.should_skip_emoji_reaction_event(
                    ev, count_emoji_reactions=False
                )
            )
            self.assertFalse(
                event_snapshot.should_skip_emoji_reaction_event(
                    ev, count_emoji_reactions=True
                )
            )


class EmojiReactionConfigTests(unittest.TestCase):
    def test_plugin_config_default_and_roundtrip(self):
        default_cfg = models.PluginConfig()
        self.assertFalse(default_cfg.count_emoji_reactions)
        self.assertFalse(default_cfg.to_dict()["count_emoji_reactions"])

        enabled_cfg = models.PluginConfig.from_dict({"count_emoji_reactions": True})
        self.assertTrue(enabled_cfg.count_emoji_reactions)
        self.assertTrue(enabled_cfg.to_dict()["count_emoji_reactions"])

        fallback_cfg = models.PluginConfig.from_dict({})
        self.assertFalse(fallback_cfg.count_emoji_reactions)

    def test_schema_and_i18n_contain_count_emoji_reactions(self):
        schema_path = REPO_ROOT / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8-sig"))
        self.assertIn("count_emoji_reactions", schema)
        self.assertEqual(schema["count_emoji_reactions"]["type"], "bool")
        self.assertIs(schema["count_emoji_reactions"]["default"], False)

        for locale in ("zh-CN.json", "en-US.json", "ru-RU.json"):
            i18n_path = REPO_ROOT / ".astrbot-plugin" / "i18n" / locale
            data = json.loads(i18n_path.read_text(encoding="utf-8-sig"))
            self.assertIn("count_emoji_reactions", data["config"])
            self.assertTrue(data["config"]["count_emoji_reactions"]["description"])
            self.assertTrue(data["config"]["count_emoji_reactions"]["hint"])
