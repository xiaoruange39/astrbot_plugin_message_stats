![:name](https://count.getloli.com/@astrbot_plugin_message_stats?name=astrbot_plugin_message_stats&theme=green&padding=7&offset=0&align=top&scale=1&pixelated=1&darkmode=auto&prefix=0)

# AstrBot 群发言统计插件

> 🤖 **此插件由AI辅助生成**

一个功能强大的AstrBot群消息统计插件，支持自动统计群成员发言次数并生成排行榜，内置 **默认模板（经典浅色）** 及 **手绘卡通 / 液态玻璃 / 晴雪雪夜 / 手记 / 极客** 5 套深浅色主题。

**浅色主题一览（手绘卡通 / 液态玻璃 / 晴雪 / 手记 / 极客）**

![浅色主题预览](docs/preview_themes_light.webp)

**深色主题一览（手绘卡通 / 液态玻璃 / 雪夜 / 手记 / 极客）**

![深色主题预览](docs/preview_themes_dark.webp)

## 🚀 安装说明

### 方式一：直接下载
1. 下载插件压缩包 `astrbot_plugin_message_stats.zip`
2. 解压到AstrBot插件目录：`/AstrBot/data/plugins/`
3. 重启AstrBot

### 方式二：Git克隆
```bash
cd /AstrBot/data/plugins/
git clone https://github.com/xiaoruange39/astrbot_plugin_message_stats.git
```

## 📖 使用方法

### 基础命令

#### 帮助菜单
- `#发言榜帮助` - 以图片形式显示全部指令（别名：`#发言帮助`、`#发言榜菜单`、`#水群榜帮助`、`#发言统计帮助`）
  - 帮助图片按内容缓存在 `data/cache/help_images/`，指令、主题、字体或版本没有变化时直接复用，不会重复渲染
  - 渲染不可用（未装 Playwright、渲染失败或渲染模式为 `text`）时自动回退为文字帮助

#### 查看排行榜
- `#发言榜` - 查看总发言排行榜
- `#今日发言榜` - 查看今日发言排行榜  
- `#本周发言榜` - 查看本周发言排行榜
- `#本月发言榜` - 查看本月发言排行榜
- `#本年发言榜` - 查看本年发言排行榜
- `#去年发言榜` - 查看去年发言排行榜
- `#昨日发言榜` - 查看昨日发言排行榜（别名：`#昨天发言榜`、`#昨日排行`）

#### 管理命令（默认针对当前群独立设置，填 `跟随全局` 恢复默认，加 `全局` 修改全局默认）
- `#本群发言榜设置` - 查看本群当前生效的主题、人数、趋势、贴表情统计、头衔风格、刷新周期与消息内容缓存状态（别名：`#发言榜本群设置`、`#发言榜头衔风格`、`#查看头衔风格`）
- `#设置发言榜主题 [主题 / 跟随全局 / 全局 <主题>]` - 单独切换本群（或全局默认）排行榜与个人统计卡主题（支持 `默认模板`、`手记`、`手记深色`、`极客`、`极客浅色`、`晴雪`、`雪夜`、`液态玻璃`、`卡通`；别名：`#设置排行榜主题`）
- `#设置发言榜数量 [数量 / 跟随全局 / 全局 <数量>]` - 单独设置本群（或全局默认）排行榜显示人数（1-100）
- `#设置发言榜趋势 [开/关/2-30 / 跟随全局]` - 单独设置本群趋势显示开关与总榜趋势统计天数（别名：`#设置排行榜趋势`）
- `#设置发言榜贴表情 [开/关 / 跟随全局]` - 单独设置本群是否将 QQ 群贴表情回应计入发言次数（别名：`#设置贴表情统计`）
- `#设置发言榜头衔风格 [风格 / 跟随全局]` - 单独设置本群的 LLM 头衔风格（如 `抽象`、`文艺`、`修仙`、`中二`、`赛博`、`打工人`、`默认`；别名：`#设置头衔风格`）
- `#设置发言榜头衔周期 [天/星期/月/增量 / 跟随全局 / 全局 <周期>]` - 单独设置本群（或全局默认）LLM 头衔自动刷新周期（别名：`#设置头衔刷新周期`、`#设置头衔周期`）
- `#设置发言榜头衔名额 [1-100 / 0(全部) / 跟随全局 / 全局 <名额>]` - 限制仅排行榜前 N 名参与 LLM 头衔生成/刷新与 QQ 群头衔下发（别名：`#设置头衔名额`、`#设置头衔前几名`）
- `#备份群头衔` - 手动立即备份本群所有成员当前的原始 QQ 群专属头衔（别名：`#备份专属头衔`，仅机器人为 QQ 群主时生效）
- `#恢复群头衔 [@某人 或 QQ号]` - 将本群全体（或指定成员）由插件下发的 QQ 专属头衔一键还原为备份的原头衔（别名：`#恢复原头衔`、`#还原群头衔`）
- `#设置发言榜图片 [模式]` - 设置显示模式（1=图片，0=文字）
- `#清除发言榜单` - 清除本群发言统计数据

#### 个人统计与头衔黑名单命令
- `#查看发言` - 查看自己或指定群成员的发言统计（支持@和QQ号）
- `#查询发言` - `#查看发言` 的别名
- `#我的发言` - `#查看发言` 的别名
- `#发言榜里程碑` - 查看个人里程碑成就卡片（别名：`#发言里程碑`）
- `#不想玩头衔 [全局 / @某人]` - 自助屏蔽自己的头衔生成与 QQ 群头衔下发，不影响正常发言统计与排行，且会自动恢复原有 QQ 群头衔；管理员可 `@某人` 代为加入黑名单（别名：`#屏蔽头衔`、`#关闭我的头衔`、`#退出头衔`）
- `#开启我的头衔 [@某人]` - 取消头衔屏蔽，重新参与头衔生成（别名：`#取消屏蔽头衔`、`#参与头衔`、`#恢复我的头衔`）
- `#头衔黑名单` - 查看本群当前头衔黑名单与 QQ 原专属头衔备份状态（别名：`#查看头衔黑名单`）

#### 缓存管理命令
- `#刷新发言榜群成员缓存` - 手动刷新群成员缓存
- `#发言榜缓存状态` - 查看缓存状态

#### 定时功能命令
- `#发言榜定时状态` - 查看定时任务状态
- `#手动推送发言榜` - 手动推送排行榜
- `#设置发言榜定时时间 [时间]` - 设置定时推送时间
- `#设置发言榜定时群组 [群号]` - 添加定时推送群组
- `#设置发言榜定时群组 [群号1] [群号2]` - 添加多个定时推送群组
- `#删除发言榜定时群组 [群号]` - 删除定时推送群组
- `#启用发言榜定时` - 启用定时推送
- `#禁用发言榜定时` - 禁用定时推送
- `#设置发言榜定时类型 [类型]` - 设置定时推送类型

### 使用示例

```
#发言榜
总发言排行榜
发言总数: 156
━━━━━━━━━━━━━━
第1名：小明·45次（占比28.85%）
第2名：小红·32次（占比20.51%）
第3名：小刚·28次（占比17.95%）
```

```
#设置发言榜数量 10
排行榜显示人数已设置为 10 人！
```

```
#设置发言榜图片 1
排行榜显示模式已设置为 图片模式！
```

```
#设置发言榜定时时间 20:00
定时推送时间已设置为 20:00
```

## ⚙️ 配置说明

### 插件配置

| 配置项 | 类型 | 默认值 | 说明 |
|--------|------|--------|------|
| `theme` | string | `default` | 全局默认排行榜与个人卡片主题风格：`default`（默认模板经典浅色）、`cartoon_light`（手绘卡通浅色）、`cartoon_dark`（手绘卡通深色）、`liquid_glass`（液态玻璃）、`liquid_glass_dark`（液态玻璃暗色）、`snow`（晴雪）、`snow_dark`（雪夜）、`scrapbook`（手记浅色）、`scrapbook_dark`（手记深色）、`geek`（极客深色）、`geek_light`（极客浅色） |
| `font_path` | string | `` | 自定义图片字体路径，支持绝对路径或相对插件目录路径；极客与手记主题使用各自内置免费商用专属字体，其余主题留空使用默认字体 |
| `auto_theme_switch` | bool | `false` | 按时间切换所选主题的深浅色版本（如白天 `scrapbook` / `geek_light` / `snow`，夜间 `scrapbook_dark` / `geek` / `snow_dark`） |
| `theme_switch_light_time` | string | `06:00` | 浅色主题开始时间，格式 HH:MM |
| `theme_switch_dark_time` | string | `18:00` | 深色主题开始时间，格式 HH:MM |
| `rand` | int | `20` | 全局默认排行榜显示人数（1-100），可在 `timer_tasks` 中按群单独覆盖 |
| `rank_trend_enabled` | bool | `true` | 全局默认是否显示排行榜跨周期涨跌、名次变化和总榜近期趋势，可按群单独覆盖 |
| `rank_trend_days` | int | `7` | 全局默认总榜近期趋势统计天数（2-30），可按群单独覆盖 |
| `render_mode` | string | `playwright` | 排行榜渲染方式：`playwright`（本地 Chromium 图片）、`t2i`（AstrBot 文转图服务）、`text`（纯文字）、`pdf`（本地 Chromium 导出 PDF 文件）。图片模式下 playwright/t2i 自动互相降级，均失败回退文字 |
| `detailed_logging_enabled` | bool | `true` | 是否开启详细日志记录 |
| `count_emoji_reactions` | bool | `false` | 全局默认是否将 QQ 群消息贴表情回应（如 `group_msg_emoji_like` / `reaction`）计入发言次数，可按群单独覆盖 |
| `timer_tasks` | template_list | `[]` | **群组独立配置与定时推送任务**（融合列表）：支持直接勾选 AstrBot 已存在的群聊（`"_special": "umo"`），既可添加「全部群聊」规则一次填完所有群，也可添加「指定群聊 / 单群独立设置」规则按群单独配置定时推送、主题风格、显示人数、趋势开关、趋势天数、贴表情统计、头衔风格与头衔刷新周期 |
| `milestone_enabled` | bool | `false` | 发言里程碑推送，用户发言达到里程碑次数时自动推送个人成就卡片 |
| `milestone_targets` | list | `[666, 1000, 2333, 5000, 6666, 10000, 23333]` | 触发推送的发言次数里程碑列表 |
| `blocked_users` | list | `[]` | 屏蔽用户列表 |
| `blocked_groups` | list | `[]` | 屏蔽群聊列表（支持直接在 WebUI 选择 AstrBot 已存在群聊或填写群号） |
| `tg_bot_token` | string | `` | Telegram Bot Token，填写后可获取TG用户真实头像 |
| `dc_bot_token` | string | `` | Discord Bot Token，填写后可获取DC用户真实头像 |
| `llm_enabled` | bool | `false` | 启用 LLM 发言头衔分析，定时推送排行榜时生成个性化头衔 |
| `llm_provider_id` | string | `` | LLM Provider ID，留空使用默认 |
| `llm_title_style` | string | `default` | 全局默认头衔生成风格：`default`（趣味综合）、`abstract`（抽象发癫）、`literary`（文艺诗意）、`xianxia`（修仙武侠）、`chuuni`（中二幻想）、`cyber`（赛博科技）、`workplace`（职场打工人）、`custom`（自定义提示词），可在 `timer_tasks` 中按群单独覆盖 |
| `llm_system_prompt` | text | 默认提示词 | 全局头衔生成自定义提示词模板（选择 `custom` 或默认风格下手动修改时生效） |
| `llm_max_retries` | int | `2` | LLM 调用失败时的重试次数 |
| `llm_min_daily_messages` | int | `0` | 头衔刷新最小发言增量阈值（0 表示新周期内有新发言即刷新） |
| `llm_refresh_period` | string | `daily` | 全局默认头衔自动刷新周期：`daily`（按天）、`weekly`（按星期，每周一为界）、`monthly`（按月，每月1日为界）、`increment`（仅按累计发言增量），可在 `timer_tasks` 中按群单独覆盖 |
| `llm_title_top_n` | int | `0` | 仅前 N 名生成/刷新头衔与下发 QQ 群头衔（`0` = 不额外限制，跟随排行榜显示人数 `rand`），可在 `timer_tasks` 中按群单独覆盖 |
| `llm_cache_message_content` | bool | `false` | 是否环形缓存群友近期纯文本发言，用于结合真实聊天内容与口头禅生成头衔（关闭时不记录任何发言文本） |
| `llm_max_cached_messages` | int | `30` | 开启发言内容缓存后，每位成员最多保留的近期文本条数（5-100） |
| `llm_enable_on_manual` | bool | `false` | 手动查询排行榜时也调用LLM分析（会产生Token消耗） |
| `llm_sync_qq_title` | bool | `false` | 生成新头衔时同步下发为群友真实的 QQ 群专属头衔（仅 OneBot v11 / `aiocqhttp` 平台且机器人为 QQ 群主时生效；开启/下发前自动备份原头衔，关闭后自动无损还原） |
| `llm_sync_qq_title_interval` | int | `3` | 下发/恢复 QQ 群专属头衔时的防风控基础间隔秒数（1-30 秒，实际附带 `0.85x~1.35x` 随机抖动，且跨群全局串行排队、自动去重与风控熔断） |
| `llm_title_blocked_users` | list | `[]` | 头衔生成黑名单（支持纯 `用户ID` 全群生效或 `群号:用户ID` 单群生效），列表内成员仍正常统计发言与上榜，但不会生成或下发头衔 |

### 配置方式
1. 通过AstrBot Web面板配置（推荐）
2. 通过命令配置
3. 编辑配置文件：`data/config.json`

### 群组独立配置与定时推送融合 & 自动检测已存群聊

在 Web 配置页的 **「群组独立配置与定时推送任务」**（`timer_tasks`）中，定时推送与按群解耦参数已融合为一处：

- **支持一键全群或单群精细覆盖**：可添加「全部群聊 · 一次填完所有群」统一规则、「指定群聊 · 定时推送与独立配置」或「单个/指定群聊 · 仅独立设置（不开启定时推送）」规则。覆盖优先级严格遵循：`单群独立规则 > 多群批量规则 > 全部群聊统一规则 > 全局默认设置`。
- **支持按群独立解耦的全部项**：排行榜与个人卡片主题风格（`theme`）、排行榜显示人数（`rand`）、趋势显示开关（`rank_trend_enabled`）、总榜趋势天数（`rank_trend_days`）、是否计入贴表情（`count_emoji_reactions`）、头衔生成风格与专属提示词（`title_style` / `custom_prompt`）、头衔刷新周期（`llm_refresh_period`）。
- **自动检测 AstrBot 已存在群聊**：接入 AstrBot 原生会话选择器（`"_special": "umo"`），点击即可直接搜索并勾选已存在群聊（带真实群名），同时启动时自动从 AstrBot `data_v4.db` 与 OneBot 群列表预加载会话标识，免去手敲群号与等待群消息唤醒。

### LLM 多风格头衔与 QQ 群专属头衔同步

开启 `llm_enabled` 后，插件可根据群友的发言次数、排名、活跃天数、表情包占比及近期聊天话题自动生成个性化头衔与配色徽章：

- **内置风格预设（`llm_title_style`）**：支持 `default`（趣味综合）、`abstract`（抽象发癫）、`literary`（文艺诗意）、`xianxia`（修仙武侠）、`chuuni`（中二幻想）、`cyber`（赛博科技）、`workplace`（职场打工人）7 套风格预设，以及 `custom`（自定义提示词）。切换风格后，下一次生成会自动按新风格刷新群友头衔。
- **按群独立头衔风格与刷新周期**：可在上方融合规则列表中为不同群聊单独指定头衔风格、专属提示词及刷新周期，也可在群内由管理员发送 `/设置发言榜头衔风格 文艺`、`/设置发言榜头衔周期 星期`（或填 `跟随全局`）快捷调整。
- **按周期自动刷新（`llm_refresh_period`）**：支持 `daily`（按天）、`weekly`（按星期，周一为界）、`monthly`（按月，1 日为界）或 `increment`（仅按发言增量）刷新；同一周期内不重复消耗 Token，完全未发言的沉默群友也不会无故重刷。
- **基于聊天内容生成头衔（`llm_cache_message_content`）**：插件默认仅统计发言次数与贴图计数、不保存任何聊天文本；开启此开关后，会在独立的 `message_contents/` 环形缓存中保留每人最近 N 条（`llm_max_cached_messages`，默认 30 条）清洗后的纯文本发言，让 LLM 结合群友常聊的话题、爱好与口头禅生成高度个性化的头衔。
- **同步下发为 QQ 群专属头衔（`llm_sync_qq_title`）与原头衔自动备份恢复**：开启后，群友每次获得新生成的头衔时，插件会通过 OneBot v11（`aiocqhttp`，如 NapCat / Lagrange）调用 `set_group_special_title` 将头衔真实下发到群友名字旁。
  - 🏅 **仅前 N 名刷新头衔（`llm_title_top_n`）**：可在全局或单群规则中限定仅排行榜前 N 名生成/刷新并下发头衔（也支持管理员发送 `/设置发言榜头衔名额 10`），节省 Token 并从源头降低写接口频率。
  - 🛡️ **原头衔自动备份、关闭还原与五重防风控**：插件启动/OneBot 连入时及首次下发前会自动将成员原有 QQ 群专属头衔备份至 `qq_title_backups.json`（带写保护锁，跨天多次刷新绝不覆盖原头衔），关闭开关或执行 `/恢复群头衔` 时自动无损还原；下发与恢复内置防风控间隔（`llm_sync_qq_title_interval`，默认 3 秒 + `0.85x~1.35x` 随机抖动）、跨群全局串行队列、相同头衔去重、连续失败/风控熔断保护，且不阻塞排行榜发图。
  - 🚫 **头衔生成黑名单（`llm_title_blocked_users`）**：不想参与头衔玩法的群友可在群内发送 `/不想玩头衔` 自助退出（管理员也可 `@某人` 或在 Web 面板填写 `用户ID` / `群号:用户ID`），屏蔽后不影响正常的发言次数统计与榜单排名，且若此前已下发过插件头衔会自动还原其原群头衔。
  - ⚠️ **权限说明**：QQ 官方限制只有 **QQ 群主** 才能设置群成员专属头衔；若机器人在某群仅为管理员/普通成员，或该群属于 QQ 官方 Bot / Telegram / Discord / 飞书平台，插件会自动跳过下发，不影响排行榜正常推送。

### PDF 导出与跨容器部署

把「图片渲染方式」(`render_mode`) 设为 `pdf` 后，排行榜命令会发送与图片外观一致的 PDF 文件。

⚠️ **Docker/分离部署注意**：若 OneBot 实现（napcat / Lagrange 等）与 AstrBot 运行在**不同容器或主机**上，发送 PDF 文件需要在 **AstrBot 主配置**里设置 `callback_api_base`，填写 OneBot 端能访问到的 AstrBot 地址（例如同一 docker 网络下的 `http://astrbot:6185`，或宿主机 `http://<host-ip>:6185`）。原因：文件消息会把本地路径交给 OneBot 端读取，分处不同容器时 OneBot 读不到 AstrBot 的 `/tmp` 路径（报 `retcode 1200 路径不存在`）；配置 `callback_api_base` 后，AstrBot 会自动把文件注册成 http 链接交给 OneBot 下载。

- 未配置 `callback_api_base` 且发送失败时，插件会**自动改发图片**并给出提示，不会中断。
- **图片模式**（`playwright`/`t2i`）走 base64，天然跨容器，无需该配置。
- **QQ 官方 Bot**、Telegram、Discord、飞书等平台直接上传文件字节，不受此限制。

### 自定义字体

在 Web 面板的 `font_path` 中填写字体文件路径即可让排行榜、个人统计卡片和里程碑卡片优先使用该字体。支持 `.ttf`、`.otf`、`.woff`、`.woff2`、`.ttc` 字体文件。

- 留空：使用当前主题模板的默认字体。
- Pages 上传：在发言统计面板的“字体管理”中上传字体后会自动启用，并同步写入 `font_path`，Web 配置面板也能看到当前路径。
- 绝对路径：例如 `C:\\Windows\\Fonts\\msyh.ttc`。
- 相对路径：相对插件目录查找，也会尝试插件目录下的 `fonts/` 和插件数据目录下的 `resources/fonts/`。
- Pages 管理：可在面板中选择已上传字体、删除字体或恢复默认；删除当前使用字体时会自动回退默认字体。
- 路径无效或读取失败：记录 warning 后自动回退默认字体，不影响图片生成。
- 字体文件修改后会根据路径、修改时间和文件大小自动刷新缓存。

## 📁 文件结构

```
astrbot_plugin_message_stats/
├── main.py                 # 主程序文件
├── metadata.yaml          # 插件元数据
├── README.md              # 说明文档
├── requirements.txt       # 依赖包
├── config.yaml           # 配置文件
├── example_config.json   # 配置示例
├── _conf_schema.json     # 配置架构（Web面板配置定义）
├── data/                 # 数据目录
│   ├── config.json       # 用户配置
│   └── cmd_config.json   # 命令配置
├── fonts/                # 主题专属内置免费商用字体（SIL OFL 1.1）
│   ├── geek/             # 极客主题锐利字体（Chakra Petch + 未来荧黑 Glow Sans SC）
│   └── scrapbook/        # 手记主题日常手写字体（清松手写体 2 + 悠哉字体）
├── templates/            # 模板目录
│   ├── __init__.py
│   ├── help_template.html # 帮助菜单模板（自动适配深浅色）
│   ├── rank_template.html # 排行榜默认模板
│   ├── rank_template_cartoon_light.html # 手绘卡通浅色主题
│   ├── rank_template_cartoon_dark.html # 手绘卡通深色主题
│   ├── rank_template_liquid_glass.html # 液态玻璃主题模板
│   ├── rank_template_liquid_glass_dark.html # 液态玻璃暗色主题模板
│   ├── snow_base.html # 晴雪 / 雪夜共用的静态雪景（内嵌 SVG）
│   ├── rank_template_snow.html # 下雪主题排行榜
│   ├── personal_stats_snow.html # 下雪主题个人统计卡
│   ├── scrapbook_base.html # 手记主题共用横线线圈笔记本与贴纸画布
│   ├── rank_template_scrapbook.html # 手记主题排行榜（单行手写记录 + 荧光笔头衔 + 高频表情包贴纸）
│   ├── personal_stats_scrapbook.html # 手记主题个人统计卡
│   ├── geek_base.html # 极客主题 CLI 终端共用样式
│   ├── rank_template_geek.html # 极客主题排行榜
│   └── personal_stats_geek.html # 极客主题个人统计卡
└── utils/                # 工具模块
    ├── __init__.py
    ├── data_manager.py   # 数据管理
    ├── data_stores.py    # 数据存储
    ├── date_utils.py     # 日期工具
    ├── file_utils.py     # 文件工具
    ├── help_content.py   # 帮助菜单指令清单与文字回退
    ├── help_mixin.py     # 帮助菜单渲染与图片缓存
    ├── image_generator.py # 图片生成
    ├── llm_analyzer.py   # LLM 多风格头衔分析与提示词管理
    ├── message_content_store.py # 群友近期纯文本发言环形缓存
    ├── models.py         # 数据模型
    ├── platform_helper.py # 跨平台兼容辅助
    ├── qq_official_helper.py # QQ 官方 Bot 头像/昵称/群名辅助
    ├── qq_title_helper.py # OneBot QQ 群主专属头衔同步下发
    ├── sticker_stats_store.py # 群聊高频表情包统计与本地缩略图缓存
    ├── timer_manager.py  # 定时管理
    └── validators.py     # 数据验证
```

## 🌐 跨平台支持

本插件现已支持以下平台：
- **QQ（OneBot）** - 完整功能支持
- **QQ 官方 Bot**（`qq_official` / `qq_official_webhook`） - 支持统计、头像与昵称；群名称需为 bot 开通 QQ 开放平台的群管理 API，未开通时回退为默认显示
- **Telegram** - 完整功能支持
- **Discord** - 完整功能支持
- **飞书（Lark/Feishu）** - 完整功能支持

## 🤝 贡献指南

欢迎提交Issue和Pull Request！

## 📄 许可证

本项目采用 MIT 许可证。

## 👨‍💻 作者

**xiaoruange39**
- GitHub: [@xiaoruange39](https://github.com/xiaoruange39)
- 插件开发：AstrBot生态贡献者
- QQ群：[QQ群](https://qm.qq.com/q/8kdJ2Bzf6S)

## 🙏 致谢

感谢以下项目和插件的参考：
- [AstrBot框架](https://astrbot.app/) - 强大的多平台聊天机器人框架
- [yunzai-plugin-example](https://github.com/KaedeharaLu/yunzai-plugin-example) - 原始插件基础架构参考

---

**如果这个插件对您有帮助，请给个⭐支持一下！**
