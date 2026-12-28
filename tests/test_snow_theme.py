import json
import logging
import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import ModuleType
from unittest.mock import patch


ROOT = Path(__file__).parents[1]


def _load_generator():
    # 只加载图片生成模块，不启动 AstrBot 或浏览器。
    package = ModuleType('snow_utils')
    package.__path__ = [str(ROOT / 'utils')]
    api = ModuleType('astrbot.api')
    api.logger = logging.getLogger('snow_test')
    with patch.dict(sys.modules, {
        'snow_utils': package, 'astrbot': ModuleType('astrbot'), 'astrbot.api': api,
    }):
        from snow_utils import image_generator
        return image_generator


images = _load_generator()


class SnowThemeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.config = images.PluginConfig()
        self.generator = images.ImageGenerator(self.config)
        await self.generator._init_jinja2_env()

    async def test_switches_with_cached_rank_and_personal_templates(self):
        self.config.auto_theme_switch = True
        user = images.UserData('42', '雪 <兔>', 12, display_trend_label='相比昨天新上榜')
        group = images.GroupInfo(group_id='12345', group_name='测试群')
        for theme in ('snow', 'snow_dark'):
            self.config.theme = theme
            for hour, minute, mode in [(5, 59, 'night'), (6, 0, 'day'), (17, 59, 'day'), (18, 0, 'night')]:
                with self.subTest(theme=theme, hour=hour, minute=minute), patch.object(images, 'datetime') as clock:
                    clock.now.return_value = datetime(2026, 12, 28, hour, minute)
                    rank = await self.generator._generate_html(
                        [user], group, '[2026年12月28日]发言榜单', '42',
                    )
                    card = await self.generator.build_personal_stats_html({
                        'nickname': user.nickname, 'user_id': '42', 'total': 12, 'rank': 1,
                        'daily': 2, 'yesterday': 0, 'weekly': 2, 'monthly': 12, 'active_days': 3,
                    })
                    for html in (rank, card):
                        self.assertIn(f'class="{mode}"', html)
                        self.assertIn('class="landscape"', html)
                        self.assertEqual(html.count('class="snow-cap"'), 1)
                        self.assertIn('雪 &lt;兔&gt;', html)
                    self.assertIn('class="row me"', rank)
                    self.assertIn('相比昨天新上榜', rank)
                    self.assertIn('100.00%', rank)
                    self.assertIn('暂无记录', card)

    async def test_only_top_three_avatars_have_snow(self):
        users = [images.UserData(str(i), f'用户{i}', 10 - i) for i in range(1, 6)]
        group = images.GroupInfo(group_id='12345', group_name='测试群')
        for theme in ('snow', 'snow_dark'):
            self.config.theme = theme
            html = await self.generator._generate_html(users, group, '发言榜单', '4')
            avatars = html.split('<div class="avatar-wrap">')[1:]
            self.assertEqual([('class="avatar-snow"' in item) for item in avatars],
                             [True, True, True, False, False])

    def test_manual_selection_and_schema(self):
        schema = json.loads((ROOT / '_conf_schema.json').read_text(encoding='utf-8'))
        self.assertEqual(schema['theme']['default'], 'default')
        for theme in ('snow', 'snow_dark'):
            self.assertIn(theme, schema['theme']['options'])
            self.config.theme = theme
            self.assertEqual(self.generator._resolve_current_theme(), theme)
