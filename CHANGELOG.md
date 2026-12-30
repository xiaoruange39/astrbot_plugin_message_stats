# 更新日志

## v2.3.2 (2026-12-30)

### 🐛 Bug 修复
- **恢复原始「默认模板」主题选项（`default`）**：
  - 修复此前 `default` 与 `cartoon_light` 重复映射到 `rank_template_cartoon_light.html`、导致原始经典蓝白默认模板 `rank_template.html` 无法被选中的问题；现在 `default` 重新映射回 `rank_template.html`，WebUI 标签更新为 `默认模板（经典浅色）`，开启昼夜自动切换时夜间自动切至 `liquid_glass_dark`。
  - 群内指令 `/设置发言榜主题` 同步补充 `默认模板` / `经典` / `default` 别名及可选清单，README 与配置项文案同步更新。
- **修复极客主题名次变化列被截断的问题**：
  - 适当放宽极客主题（`rank_template_geek.html`）表格容器至 `890px` 并将 `LAST_SEEN // DELTA` 列宽由 `196px` 扩宽至 `244px`（同时收紧多余留白，为昵称与头衔列腾出更多空间）。
  - 统一精简所有周期对比前缀（`相比昨天` / `相比前天` / `相比上周` / `相比上月` / `相比去年` / `相比前年` / `相比上一周期`），确保 `增长/下降XX% · 名次上升/下降X位` 完整展示不出现省略号截断。

### 🧪 测试改进
- 在 `tests/test_new_themes_and_stickers.py` 中补充 `default` 经典默认模板映射与昼夜自动切换测试，并同步更新极客画布宽度校验（全套 69 项单元测试全部通过）。

## v2.3.1 (2026-12-30)

### ✨ 新功能
- **新增「仅前 N 名刷新头衔」设置（`llm_title_top_n`）**：
  - 支持在全局默认设置与 `timer_tasks` 按群独立规则中限制仅排行榜前 N 名生成/刷新 LLM 头衔并下发 QQ 群专属头衔（默认 `0` = 跟随排行榜显示人数 `rand`）；定时推送同步优化为先按周期排序截取前 N 名再调用 LLM，排名超出 N 的成员仍正常上榜但不消耗 Token 也不下发头衔。
  - 新增管理员指令 `/设置发言榜头衔名额 [1-100 / 0(全部) / 跟随全局 / 全局 <数量>]`（别名 `/设置头衔名额`、`/设置头衔前几名`），并在 `/本群发言榜设置` 状态面板中展示当前名额与防风控下发间隔。
- **QQ 群专属头衔下发五重防风控保护（`llm_sync_qq_title_interval`）**：
  - 新增防风控间隔设置 `llm_sync_qq_title_interval`（默认 `3` 秒，WebUI 1~30 秒可调），每次写接口请求后自动叠加 `0.85x~1.35x` 随机抖动模拟人工节奏。
  - 新增跨群全局异步串行写锁（多群同时定时推送严格逐条排队）、目标头衔与当前 QQ 头衔一致时自动去重跳过、命中风控/频繁关键词或连续失败 3 次立即熔断中止保护；下发流程改为不阻塞排行榜图片发送。

### 🎨 视觉与配置体验优化
- **手记主题质感升级**：
  - 贴纸改用 SVG 哑光纸质滤镜（适度降低饱和度、抬升暗部黑位保护手写字迹、叠加微观未涂布纸张纤维颗粒与贴面接触阴影，无玻璃反光）并搭配多色手撕锯齿边和纸胶带。
  - 笔记本右下角厚书页切口重构为逐页相位对齐的 **45° 无缝斜接折角**，消除拼接缝并呈现自然立体受光过渡。
- **极客主题护眼低眩光配色**：
  - 深色版改为柔和炭灰蓝底色（`#181c24`）配护眼柔灰白字色（`#c5cedd`）及降饱和 ANSI 强调色；浅色版改为温润米灰底色（`#f1efe9`）配石墨灰文字，显著降低阅读眩光。
- **精简主题命名与规则提示**：
  - 将主题展示名精简为 `手记（浅色）`、`手记（深色）`、`极客（深色）`、`极客（浅色）`；优化 `apply_to_all_groups` 配置文案，明确其一键全群定时推送及覆盖全局默认的优先级关系。
- **更新 README 全主题预览图**：
  - 将 README 顶部预览图更新为覆盖全部 5 套深浅色主题（手绘卡通 / 液态玻璃 / 晴雪雪夜 / 手记 / 极客，共 10 款）的实机对比长图（`docs/preview_themes_light.webp`、`docs/preview_themes_dark.webp`）。

### 🧪 测试改进
- 补充 `llm_title_top_n` 全局/单群覆盖及定时推送截断测试、防风控去重/抖动/熔断测试，并修复 `test_new_themes_and_stickers.py` 独立运行时的 `PIL` 模块隔离问题（全套 68 项单元测试全部通过）。

## v2.3.0 (2026-12-30)

### ✨ 新功能
- **新增「手记」与「极客」两套主题（均含深浅色）**：
  - **手记（`scrapbook` / `scrapbook_dark`）**：采用厚壳双金属线圈（Wire-O）横线笔记本排版，群友数据如日常水笔亲手写在横线上（单行呈现，无卡片框与冗余引导点线），头衔采用半透明斜头荧光笔涂抹效果；自动统计并缓存各群当日高频表情包缩略图，以大小错落、手工剪刀梯形/缺角裁剪的纸质贴纸形态贴于纸面，部分手写墨迹自然覆盖于贴纸之上。内置免费商用日常手写字体（`清松手写体 2` + `悠哉字体`，SIL OFL 1.1）。
  - **极客（`geek` / `geek_light`）**：采用 `btop` / `tmux` / `fastfetch` 风格的紧凑终端 TUI 布局，高信息密度、严谨列对齐与分段式活跃占比进度条；内置免费商用锐利字体（`Chakra Petch` + `未来荧黑 Glow Sans SC`，SIL OFL 1.1），与手记主题一样互不被全局卡通字体覆盖。
  - 新增管理员指令 `设置发言榜主题 [手记/极客/晴雪/... | 跟随全局]`，排行榜与个人发言统计卡片同步适配。
- **配置按群解耦与定时推送任务融合（`timer_tasks`）**：
  - 将排行榜视觉主题（`theme`）、显示人数（`rand`）、趋势开关（`rank_trend_enabled`）、总榜趋势天数（`rank_trend_days`）、是否计入贴表情（`count_emoji_reactions`）、头衔生成风格与专属提示词（`title_style` / `custom_prompt`）、头衔自动刷新周期（`llm_refresh_period`）全部解耦为支持按群独立设置，未覆盖项自动继承上层或全局默认设置。
  - 将「定时推送任务」与「按群解耦设置」融合为统一的 **「群组独立配置与定时推送任务」** 全宽列表，提供 **「全部群聊 · 一键全群定时推送」**、**「指定群聊 · 定时推送与独立配置」** 与 **「单个/指定群聊 · 仅独立设置（不开启定时推送）」** 三种模板，遵循 `单群独立规则 > 多群批量规则 > 全部群聊统一规则 > 全局默认` 的层叠优先级（完全向后兼容旧版配置）。
- **自动检测 AstrBot 已存在群聊（免手敲群号）**：
  - 目标群组（`target_groups`）与屏蔽群聊（`blocked_groups`）接入 AstrBot 原生会话选择器（`"_special": "umo"`），可在 WebUI 直接搜索并勾选已存在的群聊（显示真实群名称）。
  - 插件启动时自动从 AstrBot `data_v4.db` 会话库及 OneBot `get_group_list` 预加载已有群聊的 `unified_msg_origin` 与群名称，新配置的推送群无需再等待群内有人发言即可直接推送。
- **QQ 群专属头衔真实同步下发、原头衔自动备份与关闭还原**：
  - 新增 `llm_sync_qq_title` 开关（默认关闭）。开启后，通过 LLM 为群友生成新头衔时会同步调用 OneBot v11（`aiocqhttp`，如 NapCat、Lagrange）`set_group_special_title` 接口下发为真实的 QQ 群专属头衔（仅机器人为该 QQ 群群主时生效，非群主或非 OneBot 平台自动安全跳过）。
  - **原头衔预备份与无损还原**：插件启动/OneBot 反向 WebSocket 连入时及每次首次下发前，自动将群主群所有成员原有的 QQ 专属头衔备份至 `qq_title_backups.json`（带写保护锁，跨天多次刷新绝不覆盖真正的原头衔）；后续关闭 `llm_sync_qq_title` 开关（或管理员执行 `恢复群头衔`）时，自动将曾被插件修改过的成员还原为原头衔（原无头衔成员自动清空还原）。
- **新增头衔生成黑名单（`llm_title_blocked_users`）**：
  - 不想参与头衔玩法的群友可在群内发送 `不想玩头衔`（别名 `屏蔽头衔` / `关闭我的头衔` / `退出头衔`）自助屏蔽（发送 `开启我的头衔` 可随时重新参与，管理员也可 `@某人` 或在 WebUI 填写 `用户ID` / `群号:用户ID` 管理），不影响正常发言统计与榜单排名；若此前已下发过插件头衔，加入黑名单时自动还原其原 QQ 群头衔。
- **多风格头衔预设、按天/周/月周期刷新与聊天内容分析**：
  - 新增 `llm_title_style` 头衔风格预设，内置 **趣味综合（`default`）**、**抽象发癫（`abstract`）**、**文艺诗意（`literary`）**、**修仙武侠（`xianxia`）**、**中二幻想（`chuuni`）**、**赛博科技（`cyber`）**、**职场打工人（`workplace`）** 7 套风格提示词与 `#RRGGBB` 推荐色板，以及 **自定义提示词（`custom`）**。
  - 新增 `llm_refresh_period` 头衔刷新周期，支持 **按天（`daily`）**、**按星期（`weekly`，周一为界）**、**按月（`monthly`，1 日为界）** 或 **仅按发言增量（`increment`）** 自动刷新，同周期内不重复消耗 Token。
  - 新增 `llm_cache_message_content` 与 `llm_max_cached_messages` 开关：开启后在独立环形缓存中保留每人近期清洗后的纯文本发言（自动剥离链接/CQ 码并淘汰旧消息），结合群友真实聊天话题、兴趣与口头禅定制专属头衔；关闭时不记录任何聊天文本。
- **群内独立设置与头衔管理指令扩展**：
  - 新增 `本群发言榜设置`（别名 `发言榜本群设置` / `发言榜头衔风格`）、`设置发言榜主题`、`设置发言榜趋势`、`设置发言榜贴表情`、`设置发言榜头衔风格`、`设置发言榜头衔周期`，并升级 `设置发言榜数量` 支持单群覆盖、`跟随全局` 重置与 `全局 <值>` 修改全局默认，所有修改双向同步回 WebUI 配置。
  - 新增 `不想玩头衔`、`开启我的头衔`、`头衔黑名单`、`备份群头衔`、`恢复群头衔` 指令。

### 🔧 技术改进
- 新增 `utils/sticker_stats_store.py`（基于内容 MD5 去重统计群聊高频表情包并异步缓存轻量缩略图）、`utils/message_content_store.py`（有界纯文本发言环形缓存）与 `utils/qq_title_helper.py`（多实例 OneBot 客户端定位、群主预检与 6 字/18 字节安全清洗限速下发）。
- 同步更新中 / 英 / 俄三语配置国际化文案、帮助菜单卡片指令清单，并新增 `test_qq_special_title_sync.py`、`test_llm_title_styles.py`、`test_title_refresh_and_content_cache.py`、`test_new_themes_and_stickers.py`、`test_per_group_decoupled_rules.py` 等完整单元测试套件。

## v2.2.8 (2026-12-28)

### ✨ 新功能
- **下雪主题**：排行榜和个人发言统计卡片新增晴雪（`snow`）和雪夜（`snow_dark`）两种风格。在「排行榜主题风格」中任选其一，开启「自动主题切换」即可按设定时间切换晴雪与雪夜。默认主题不变。
- **雪景装饰**：卡片顶部加入屋檐积雪，背景配有飘雪、松林、雪人和暖灯小屋。排行榜前三名另有金银铜奖牌和头像积雪。雪景采用内嵌 SVG 绘制，无需下载额外素材。

### 🐛 Bug 修复
- **自动主题切换**：修复 T2I 排行榜跨时段后仍沿用旧主题的问题，并修复选择液态玻璃暗色（`liquid_glass_dark`）后，夜间误切换为手绘卡通深色的问题。

## v2.2.7 (2026-11-26)

### 🐛 Bug 修复

- **查看发言**现在遵循 `render_mode`。选择 `t2i` 时优先使用 AstrBot 文转图，失败后尝试 Playwright。选择 `text` 或两种图片渲染均失败时，返回文字统计。[#63](https://github.com/xiaoruange39/astrbot_plugin_message_stats/issues/63)

### 🔧 平台适配

- **QQ 官方 Bot**（`qq_official` / `qq_official_webhook`）优先使用群消息作者的 `member_nickname` 和 `avatar`，并随发言统计保存。群昵称按群缓存，旧事件缺少头像时沿用已保存的头像。[QQ 开放平台更新日志](https://bot.qq.com/wiki/develop/api-v2/changelog.html#_20261116)

## v2.2.6 (2026-10-28)

### 🐛 Bug 修复
- **Web 字体上传失败**：补齐字体文件名清理所需的 `re` 模块导入，避免上传时出现 `NameError: name 're' is not defined`
- **QQ 官方 Bot @ 标签显示为纯文本**：“查看发言”在官方 Bot 平台改为直接发送结果，避免框架的引用/@ 装饰将 `<qqbot-at-user ... />` 作为纯文本附加到图片消息
- **查看发言命令未终止事件**：补充命令结果后的事件终止处理，防止继续进入默认 LLM 或其他回复流程

## v2.2.5 (2026-09-20)

### ✨ 新功能
- **排行榜跨周期趋势**：周期榜支持显示相比昨天、上周、上月、去年等上一周期的发言数变化和名次变化；新上榜成员显示“相比上一周期新上榜”
- **总榜近期活跃趋势**：总榜支持显示近期趋势上升、下降或平稳，统计天数可配置（默认近 7 天）
- **趋势显示开关**：新增 `rank_trend_enabled` 配置，可一键开启或关闭排行榜趋势信息

### 🎨 界面改进
- 趋势文案从单独的箭头和百分比改为语义化文本，例如“相比昨天下降17% · 名次上升2位”
- 趋势信息移动到昵称和最近发言信息区域，避免右侧统计栏拥挤和文字断行
- 文字、图片、PDF 及各排行榜主题统一显示趋势信息

### 🐛 Bug 修复
- **定时推送缺少趋势文案**：定时/手动推送路径现在也会显示周期对比和总榜近期趋势；今日榜无数据回退到昨日榜时，比较基准同步改为前天

## v2.2.4 (2026-09-08)

### ✨ 新功能
- **QQ 官方 Bot 群名称支持**：`qq_official` / `qq_official_webhook` 平台的排行榜、里程碑卡片和 Web 面板不再显示 `群{openid}`，改为真实群名。官方群消息负载只带 `group_openid`、不带群名，插件改为反查官方 OpenAPI `/v2/groups/{group_openid}/info`（实现参考 astrbot_plugin_qqadmin_official）

### 🔧 技术改进
- `utils/qq_official_helper.py` 新增 `fetch_official_group_name()`：借 botpy 的 `Route` + 适配器 client 已鉴权的 HTTP 客户端发请求；`client.api` 在调用时才读，避免 webhook 适配器登录后替换 `client.api`/`client.http` 导致拿到未鉴权的旧实例
- 查询结果带 TTL 缓存（命中 1 小时）与失败退避（网络/服务端故障 5 分钟；权限被拒或未装 botpy 24 小时），并对同群并发查询加锁，避免每条消息都打一次请求
- 群名查询位于消息处理路径上，单独设 5 秒超时，不沿用 webhook 适配器 `BotHttp` 自带的 300 秒超时
- 只对形如官方群 openid 的 ID 发起查询，频道消息（`group_id` 是数字 `channel_id`）直接跳过
- `_cache_group_name()` 改为返回解析出的群名，记录发言时一并写入群数据文件；`_get_group_name()` 在 PlatformHelper 取不到时补一次官方 OpenAPI 查询，覆盖定时推送/里程碑自动推送这类无事件对象的场景
- 新增 `tests/test_qq_official_group_name.py`（7 个用例），覆盖缓存命中、失败退避分级、并发合并请求、无事件对象时经 `Context` 找官方 client，以及频道 ID 与非官方平台跳过

> ⚠️ **需要开通群管理 API**：`/v2/groups/*` 属于 QQ 开放平台的进阶能力，未为 bot 开通时该接口会返回权限错误，群名仍回退为默认显示（插件会按 24 小时退避，不会反复请求）。

## v2.2.3 (2026-08-22)

### ✨ 新功能
- **排行榜导出 PDF**：新增 `pdf` 渲染方式，在插件配置页把「图片渲染方式」设为 `pdf` 后，所有手动排行榜命令（发言榜/今日发言榜/自定义日期榜等）改为发送 PDF 文件；PDF 由排行榜 HTML 直接渲染，外观（主题/字体/头像/头衔/背景渐变）与图片版完全一致，为单页长图式矢量 PDF，显示人数沿用 `rand` 配置
- **自动降级**：PDF 生成失败、或平台发送 PDF 文件失败时，自动降级到图片模式（内部再走 playwright→t2i→文字 的完整降级链），并给出提示

### 🔧 技术改进
- `ImageGenerator` 新增 `generate_rank_pdf()`，复用 `_generate_html()` 的同一份 HTML，用无头 Chromium 的 `page.pdf()` 渲染（`emulate_media("screen")` 保证外观一致、`print_background=True` 保留背景渐变、去页边距）
- `RankingMixin` 新增 `_render_rank_as_pdf()` 渲染分支，用框架 `File` 组件发送 PDF，文件名按标题清洗并追加日期（如 `总发言排行榜_20260822.pdf`），临时文件延迟清理
- PDF 改为 `await event.send()` 主动发送并捕获平台异常：OneBot(napcat) 与 AstrBot 分离部署（不同容器）时，File 会被转成本地路径交给 napcat 导致 `retcode 1200 路径不存在`，此时自动降级为图片并提示配置 `callback_api_base`
- 定时推送路径不受影响，仍发送图片

> ⚠️ **OneBot 分离部署提示**：若 napcat/Lagrange 等 OneBot 实现与 AstrBot 运行在不同容器或主机，PDF 文件需要 AstrBot 配置 `callback_api_base`（填 OneBot 端能访问到的 AstrBot 地址）才能下发——框架会把本地文件注册成 http 链接交给 OneBot 下载。未配置时插件会自动改发图片。图片模式因走 base64 不受此限制。

## v2.2.2 (2026-08-08)

### ✨ 新功能
- **帮助菜单图片**：新增 `#发言榜帮助`（别名 `#发言帮助`、`#发言榜菜单`、`#水群榜帮助`、`#发言统计帮助`），以手绘风格图片展示全部指令、别名和权限要求，并自动跟随当前深浅色主题和自定义字体
- **帮助图片缓存**：帮助图片按渲染 HTML 的内容哈希缓存在 `data/cache/help_images/`，指令清单、主题、字体、版本号都没有变化时直接复用已有图片，不再重复渲染；缓存目录只保留最近 6 张，旧版本自动清理
- **文字回退**：渲染模式为 `text`、图片生成器不可用或 Playwright/t2i 均渲染失败时，自动输出内容一致的文字版帮助
- **兼容写法**：`#发言榜 帮助` 这种带空格的写法同样会显示帮助菜单

## v2.2.1 (2026-08-06)

### ✨ 新功能
- **QQ 官方 Bot 头像/昵称支持**：参考 meme 插件实现，为 `qq_official` / `qq_official_webhook` 平台补充头像与昵称获取能力，排行榜与里程碑卡片不再全部显示默认彩色文字头像

### 🔧 技术改进
- 新增 `utils/qq_official_helper.py`：通过 bot `appid` 拼接官方头像 URL（`q.qlogo.cn/qqapp/{appid}/{openid}/0`），并缓存成员发言时携带的 `d.author.username`（含 `mentions` @ 目标）作为 openid→昵称映射
- 记录发言时，官方平台自动回填真实昵称与头像并持久化到 `UserData.avatar_url`
- `generate_milestone_image()` 新增 `avatar_url` 参数，里程碑卡片优先使用已存真实头像，官方 Bot 的 openid 也能展示头像

## v2.2.0 (2026-07-28)

### ✨ 新功能
- **里程碑卡片新增表情包统计**：发言里程碑卡片现在显示表情包/贴图/图片的数量及占总发言的百分比
- **消息类型细分统计**：`UserData` 新增 `sticker_count` / `_sticker_dates` 字段，自动检测消息组件类型（Image/Face/Sticker）分类统计并持久化

### 🔧 技术改进
- 新增 `_is_sticker_message()` 方法，遍历消息链组件类型识别贴图/图片消息
- `add_message()` 新增 `is_sticker` 参数，全程透传至数据持久层
- `generate_milestone_image()` 接收 `sticker_count` / `sticker_percentage` 渲染到模板
## v2.1.9 (2026-07-11)

### ✨ 新功能
- **指定日期发言榜**：支持查询指定单日或日期区间的发言榜，可使用“发言榜 2026年6月1日”或“2026年5月30日-2026年6月1日发言榜”等格式

### 🐛 Bug 修复
- **后台命令列表显示优化**：指定日期自然语言查询改由消息监听器识别，不再将完整正则表达式显示为命令名，同时保持原有查询语法可用

## v2.1.8 (2026-07-11)

### 🐛 Bug 修复
- **定时昨日榜支持补全**：补齐 `yesterday` 及“昨日榜/昨日/昨天”的类型解析、昨日日期范围和榜单标题，修复定时任务启动时报“无效的排行榜类型: yesterday”的问题
- **定时空数据回退修正**：仅今日榜在无数据时回退昨日，周榜、月榜等其他类型不再错误回退；今日榜回退后同步使用昨日榜标题
- **拆分后事件监听修复**：恢复 `extract_group_message_snapshot` 导入，修复自动消息监听时报 `NameError` 的问题
- **AstrBot Handler 绑定兼容性**：插件类保持直接继承 `Star`，在注册前装配拆分后的功能方法，修复消息监听和排行榜命令参数数量不匹配的问题

### ♻️ 代码重构
- 将 Web 面板、消息统计和排行榜渲染能力拆分到三个功能模块，降低 `main.py` 体积，同时保留 AstrBot 处理函数集中注册

## v2.1.7 (2026-07-10)

### 🐛 Bug 修复
- **AstrBot v4.26.5 T2I 渲染兼容性**：调用 `Star.html_render()` 时显式传入空模板数据，修复排行榜使用 t2i 模式时报 `missing 1 required positional argument: 'data'` 并回退 Playwright 的问题

- **T2I 自适应画布**：复用 Playwright 的容器宽度规则，支持 PNG/JPEG 两级渲染、本地结果校验与右侧空白裁切，保持排行榜内容的自然高度

## v2.1.6 (2026-06-29)

### 🐛 Bug 修复
- **Chromium 自动安装漏装系统依赖**：`install chromium` 成功后现在也强制执行 `install-deps`，修复 Docker/Linux 环境下二进制已安装但缺 `libnspr4.so` 等库导致浏览器无法启动的问题

## v2.1.5 (2026-06-27)

### ✨ 新功能
- **渲染方式配置**：新增 `render_mode` 配置项（playwright / t2i / text），可选本地浏览器渲染或 AstrBot 官方文转图服务
- **双向降级链**：图片模式下 playwright 和 t2i 互相作为 fallback，均失败自动降级纯文字
- **降级消息提示**：渲染降级时在聊天中告知用户当前状态

### 🐛 Bug 修复
- **Changelog 未更新**

## v2.1.4 (2026-06-21)

### ✨ 新功能
- **自动安装 Chromium 浏览器**：图片生成失败时自动运行 `playwright install chromium`，无需手动操作
- **图片失败消息提醒**：浏览器安装失败时，在聊天中提示用户并自动降级为文字排行

### 🎨 主题统一
- **卡通风格覆盖个人面板**：新建 `personal_stats_cartoon_light.html` 和 `personal_stats_cartoon_dark.html`
- `generate_personal_stats_image()` 现在根据主题自动选择模板

### 🧹 规范清理
- 删除 v1.0 旧格式 `config.yaml` 和 `example_config.json`（无代码引用）
- 移除未使用的 `bleach>=6.0.0` 依赖
- `_conf_schema.json` theme 选项精简为 5 项（删除已废弃的 bubble 主题）
- `image_generator.py` 清理 3 处 bubble 主题映射遗留
- `personal_stats.html` 补充 Content-Security-Policy meta 标签

### 🐛 Bug 修复
- **Chromium 残留文件清理**：`_cleanup_stale_temp_files()` 现在同时清理 Chromium 锁文件（之前 `isdir()` 跳过了文件类型的 `.org.chromium.Chromium.*`）

## v2.1.3 (2026-06-16)

### 🐛 Bug 修复
- **修复里程碑卡片「击败活跃群友百分比」计算错误**：此前传入模板的 `percentage` 实际是「发言占比」（个人发言数 ÷ 全群总发言数），却被显示为「击败了群内 X% 的活跃群友」，二者含义完全不同（例如排名第 1 但仅占全群 8% 发言时会错显为「击败 8%」）。现改为基于群内排名计算真实百分位：新增 `_calc_beat_percentage()`，按 `(活跃群友数 - 排名) / (活跃群友数 - 1) × 100` 计算，排名第 1 → 100%、末位 → 0%，自动推送与 `发言榜里程碑` 命令两条路径均已修正。

## v2.1.1 (2026-06-05)

### 🐛 Bug 修复
- **修复 `_cleanup_stale_temp_files` 遗漏 Chromium 临时目录清理**：启动清理仅匹配 `playwright-*`/`playwright_*`/`msgstats_pw_*` 三种前缀，遗漏了 Chromium 原生 user data dir（`org.chromium.Chromium.*`）、artifacts（`playwright-artifacts-*`）、chromium dev profile（`playwright_chromiumdev_profile-*`）和 PulseAudio socket（`pulse-*`），导致容器 OOM/kill -9/断电等异常终止后这些空目录永久残留。

## v2.1.0 (2026-06-04)

### 🐛 Bug 修复
- **修复指令触发后额外调用 LLM 浪费 Tokens**（#38）：插件注册了 `EventMessageType.ALL` 全量监听器会使每条消息 `is_wake=True`，导致 `今日发言榜` 等指令推送榜单后，框架仍会默认再调用一次 LLM 进行 AI 回复（napcat/aiocqhttp 平台尤为明显）。已修复：在全量监听器跳过命令消息时关闭默认 LLM，并参考 `astrbot_plugin_wzl_mcstatuspro` 在排行榜指令完成后追加 `event.stop_event()`，彻底终止后续事件传播；该处理不影响插件自身用于生成头衔的 LLM 请求。

## v2.0.7 (2026-05-29)

### 🎨 样式优化
- **修复卡通主题标题换行错位**：`cartoon_light` / `cartoon_dark` 主题在日期 `]` 处断行，让日期与「发言榜单」分两行显示，避免「发言榜」与「单」被拦腰拆开。

## v2.0.6 (2026-05-23)

### ✨ 新功能
- **新增 Pages 字体管理**：发言统计面板支持上传 `.ttf` / `.otf` / `.woff` / `.woff2` / `.ttc` 字体文件、选择当前字体、删除已上传字体和一键恢复默认字体；选择结果会同步写入 `font_path` 配置，Web 配置面板可同步查看。

## v2.0.5 (2026-05-23)

### ✨ 新功能
- **新增自定义字体配置**：支持通过 `font_path` 配置生成图片所用字体，路径可填写绝对路径或相对路径，排行榜、个人统计卡片和里程碑卡片均会优先使用该字体。

### 🔧 性能优化
- **优化自定义字体加载**：字体文件改为 base64 内嵌并等待浏览器字体加载完成后截图，提升 Playwright 渲染稳定性；同时按字体路径、修改时间和文件大小缓存字体 CSS，避免并发生成图片时重复读取和编码字体文件。

## v2.0.4 (2026-05-23)

### 🐛 Bug 修复
- **修复里程碑自动推送群名缺失**：自动触发里程碑卡片时优先读取已持久化的群名缓存，避免无事件对象场景下只显示 `群{group_id}`。

## v2.0.3 (2026-05-22)

### ✨ 新功能
- **新增 `#昨日发言榜` 命令**：支持查看昨日发言排行榜，别名 `#昨天发言榜` / `#昨日排行` / `#昨日水群榜` / `#昨日B话榜`
- **新增 `#查看发言` 命令**：支持查询自己或群内其他成员的发言统计，生成 Liquid Glass 毛玻璃风格的个人专属统计卡片（支持深浅色自适应）
- **戳一戳计入发言统计**：通过 `@filter.on_astrbot_loaded()` 钩子订阅底层 `on_notice` 事件，别人戳 Bot 时自动计入发言统计（仅 aiocqhttp 平台）

### 🎨 样式优化
- **个人卡片采用 Liquid Glass 毛玻璃配色**：`backdrop-filter: blur(16px)` 半透明卡片，浅色/深色模式自动适配，排名移至右上角独立圆角方块

### 🐛 Bug 修复
- **修复 LLM 头衔重新生成逻辑**：改用总发言增量代替当前周期发言数判断阈值，避免每次查榜重复触发 LLM 生成
- **修复个人卡片模板渲染失败**：修复 `jinja_env.get_template` 因缺少 FileSystemLoader 而报错的问题

### 🧹 代码清理
- **启动时清理残留临时文件**：新增 `_cleanup_stale_temp_files()`，插件初始化时自动清理超过10分钟的历史临时图片文件

## v2.0.2 (2026-05-21)

### ✨ 新功能
- **手绘卡通主题系列**：`premium_light` / `premium_dark` 替换为 `cartoon_light` / `cartoon_dark` 两款手绘卡通风格排行榜主题，采用 ZCOOL KuaiLe 卡通字体、不规则圆角、粗边框阴影偏移、星星装饰等手绘元素

## v2.0.1 (2026-05-21)

### 🐛 Bug 修复
- **修复 `#设置发言榜数量` 命令报错**：`MAX_RANK_COUNT` 类常量缺失导致 `self.MAX_RANK_COUNT` 触发 `AttributeError`，现已补全
- **修复 WebUI 排行榜输出模式选项不可选**：`_conf_schema.json` 中 `if_send_pic` 使用了不支持的 `value`/`label` 对象格式且 `default` 类型不匹配，改用标准 `options` 数组格式

## v2.0.0 (2026-05-20)

### ✨ 新功能
- **Premium 高级主题系列**：新增 `premium_light` / `premium_dark` 两款毛玻璃质感排行榜主题，支持七彩渐变标题、发光阴影、阶梯式前三名放大效果、发言占比填充条等高级视觉特性
- **自动主题切换双向映射**：`_get_auto_theme()` 新增 `light_theme_map` 深→浅映射表，`premium_dark` / `liquid_glass_dark` 在浅色时段自动切回对应的浅色版本，实现与 `liquid_glass` 一致的双向对称切换
- **Header 排版全面升级**：标题字号 32px → 40px，发言总数 36px → 44px，标签样式增强，Header 内边距和间距优化，垂直居中更完美

### 🐛 Bug 修复
- **修复表情包/语音/图片不计数**：`auto_message_listener` 使用 `if not message_str or ...` 判断导致非文本消息（`message_str` 为空）被直接跳过统计，改为 `if message_str and ...` 后只跳过命令消息，表情包/语音/图片等非文本消息正常计数
- **修复定时触发时多重发送问题**：将 `utils/timer_manager.py` 的文件锁机制修改为跨进程唯的 UUID，彻底解决了当插件存在多个实例时，锁失效导致发送重复图片的问题
- **去除多余的排行榜前缀标题**：移除了 `main.py` 和 `timer_manager.py` 生成标题时如"今日"、"本周"等前缀字样，消除与日期的重复

## v1.9.8 (2026-05-10)

### 🐛 Bug 修复

- **修复 `#设置发言榜数量` 命令报错**：`MAX_RANK_COUNT` 类常量缺失导致 `self.MAX_RANK_COUNT` 触发 `AttributeError`，现已补全
- **修复 WebUI 排行榜输出模式选项不可选**：`_conf_schema.json` 中 `if_send_pic` 使用了不支持的 `value`/`label` 对象格式且 `default` 类型不匹配，改用标准 `options` 数组格式

## v1.9.7 (2026-05-10)

### ✨ 新功能

- **Web 面板全新 UI 升级**：发言统计面板新增 Dock 栏时段切换（总/日/周/月/年）、群组迷你折线图（近7天发言趋势）、群组按总发言数排序、切换动画优化

### 🐛 Bug 修复

- **LLM 头衔频繁触发**：`llm_title` 存为空字符串 `""` 时被 `not u.llm_title` 误判为无头衔，导致每次都重新生成。已修复：改用 `bool(u.llm_title and u.llm_title.strip())` 判断有效头衔
- **`page_stats` API 群组列表顺序随机**：已修复：按总发言数降序排序

## v1.9.4 (2026-05-09)


### 🐛 Bug 修复

- **定时/手动推送排行榜类型硬编码**：`_push_to_group()` 中硬编码 `RankType.DAILY`，导致用户在 WebUI 设置的 `timer_rank_type` 配置完全无效。已修复：改为读取 `config.timer_rank_type`，定时推送和手动推送均可使用用户配置的排行榜类型。
- **`#手动推送发言榜` 群组ID格式解析错误**：当 `timer_target_groups` 中存储 `Amy:GroupMessage:1081839722` 格式时，`manual_push()` 直接传入 `_push_to_group()` 导致 `get_group_data()` 校验失败。已修复：统一添加 unified_msg_origin 格式的群组 ID 提取逻辑。
- **LLM 头衔生成重复调用浪费 Tokens**：`_push_to_group()` 中先对全体用户调用 `llm_analyzer.analyze_users()` 后才筛选已有持久化头衔的用户，导致每次推送都浪费一次 LLM 调用。已修复：先筛选出无头衔用户，只对这部分用户调用 LLM。

### 🧹 代码清理

- **移除冗余 `pydantic` 依赖**：插件中未使用 pydantic，且 AstrBot 框架已自带，`requirements.txt` 中已移除。
- **`metadata.yaml` 添加 `astrbot_version` 声明**：添加 `astrbot_version: ">=4.16"`，确保版本兼容性检查。

## v1.9.3 (2026-05-07)

### 🔐 安全改进

- **管理命令增加管理员权限限制**：为发言榜配置、清空数据、刷新缓存、手动推送和定时推送管理命令添加 `@filter.permission_type(filter.PermissionType.ADMIN)`，避免普通群成员修改配置或清除统计数据。

## v1.9.2 (2026-05-07)

### 🐛 Bug 修复

- **临时文件泄漏全面修复**：`_check_milestone()`、`show_my_milestone()`、`_push_to_group()` 三处清理代码不在 try/finally 中，send_message 抛异常时跳过清理导致 tmp 文件残留。已修复：全部改用 try/finally 确保清理。
- **异常关闭时 tmp 文件残留**：插件被 kill -9/OOM/断电时 finally 不会执行。已修复：新增 `_cleanup_stale_temp_files()`，启动时扫描清理。
- **删除冗余的 `_calculate_daily_rank` 方法**：与 `_calculate_period_rank_optimized` 逻辑重复，统一走批量优化路径。
- **`image_generator.py` 缺少 `await`**：`_load_user_item_macro_template()` 调用缺少 `await`，导致用户条目宏模板无法正确加载。
- **`data_manager.py` 不完整语句**：`cleanup_old_data()` 方法中 `except (ValueError, TypeError): self` 为无意义语句。
- **`image_generator.py` `await` 在同步方法中**：`_generate_user_item_html_safe()` 是同步方法，错误地使用了 `await`，导致插件加载报错 `await outside async function`。
- **Web 面板头衔为空**：`page_stats` API 读取了运行时字段 `display_title`，持久化存储的是 `llm_title`，Web 页面直接读文件时头衔为空。
- **Web 面板头衔颜色缺失**：`page_stats` 未返回 `title_color` 字段，前端用固定 CSS 颜色渲染，与排行榜图片不一致。
- **Web 设置中 llm_system_prompt 为空**：用户保存配置后空值被持久化，升级插件也不会被 schema 默认值覆盖。

### 🔧 性能优化

- **`_is_blocked_user/group` 改用 set 缓存**：将屏蔽用户/群聊列表预缓存为 `set`，O(n) 列表遍历 → O(1) 集合查找。
- **`_check_milestone` 里程碑 set 缓存**：将 `milestone_targets` 缓存为 `_milestone_set`，避免每次创建 O(n) 的 set。
- **切换为 orjson**：替换标准库 `json` 为 `orjson`，序列化/反序列化性能提升 2-5 倍。

### 🧹 代码简化与清理

- **简化命令方法的异常处理**：将 `_record_message_stats`、`set_rank_count` 等方法的 11 个 `except` 子句合并为统一的 `except Exception`，代码缩减 60+ 行。
- **删除未使用的 `_handle_command_exception` 方法**：该公共异常处理方法从未被调用，已删除。
- **清理重复的局部 import**：删除 `_load_unified_msg_origins`、`_save_unified_msg_origins`、`_load_group_names`、`_save_group_names` 中的 `import json`，以及 `_check_milestone` 中的 `import aiofiles`。
- **`_conf_schema.json` 类型统一**：`if_send_pic` 配置项改用 `{value, label}` 格式，默认值改为 int 类型 0/1。

### ✅ 新增测试

- **添加单元测试**：新增 `test_plugin.py`，覆盖数据模型、验证器、缓存状态等核心逻辑。

## v1.9.1 (2026-05-07)

- 跨平台真实头像获取（TG Bot API / Discord CDN）
- i18n 国际化文件全面优化
- 新增 `tg_bot_token` / `dc_bot_token` 配置项
- 新增 `aiohttp>=3.9.0` 依赖
- LLM 头衔持久化，重启后保留
- LLM 头衔稳定不变，新增用户才触发 LLM
- 头像跨平台支持（QQ qlogo / TG/DC 彩色文字回退）
- 定时任务改用文件锁防止重复推送
- 国际化文案覆盖问题修复

## v1.9.0 (2026-05-05)


- Web 数据管理面板大升级
- 群组数据删除功能
- 群名称持久化缓存
- 多项 Bug 修复
- Web 面板支持跟随系统深色/浅色模式

## v1.8.8 (2026-05-05)

- 放宽排行榜昵称显示限制
- 修复图片生成失败时 tmp 文件积累
- 修复手动查询里程碑后 tmp 文件不清理
- unified_msg_origin 持久化

## v1.8.7 (2026-05-04)

- LLM 头衔配色大师
- 修复定时推送头衔颜色丢失
- 修复 LLM 头衔不显示的问题
- 修复头衔显示为字典字符串
- 修复头衔颜色硬编码
- 修复头衔徽章垂直不对齐
- LLM 分析范围与排行榜显示人数绑定
- 修复 Fallback 渲染路径忽略头衔颜色
- 优化 Web 面板配置文案

## v1.8.5 (2026-05-04)

- 修复 `_handle_command_exception` 缺少 yield
- 修复昵称双重 HTML 转义
- 修复 TG 负数用户 ID 崩溃
- 修复定时推送没有数据
- 修复群组锁清理条件缺陷
- dirty_cache 添加大小上限

## v1.8.2 (2026-05-03)

- 修复数据丢失问题
- 修复今日发言榜无法使用
- 浏览器懒加载与高并发支持
- 按天聚合字典存储优化
- 延迟批量写入优化
- 发言里程碑推送
- 新增更新日志文档
- 紧凑 JSON 格式，文件体积减少约 50%
