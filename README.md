# GOKZ Bot — QQ and Discord

One NoneBot application runs the official QQ and Discord adapters. Both call `application.service.execute` for feature queries, calculations, validation, and writes. QQ's existing handlers are presentation and input-compatibility layers: they retain the original help image, Chinese Markdown, keyboards, aliases, and button actions. Discord presents the same feature results as English embeds/buttons. The existing repository, image, Compose project, and SQLite path are retained.

In QQ, type the command or alias on its own, or separate it from its arguments with whitespace. For example, `/s` lists server groups and `/s axekz` shows the AXE group.

## Adding a feature once

1. Add its command metadata to `application/catalog.py` and implement its behavior in `application/service.py`.
2. Return a `Result` with structured `data` plus localized default fields. Both adapters use this feature implementation automatically; a new command has a default QQ Markdown/keyboard view and a Discord slash command.
3. Add a custom renderer only when the platform needs a bespoke layout. Existing QQ views in `plugins/general.py`, `gokz_top.py`, `kzglobal.py`, and `perfectworld.py` consume shared results through `presentation/qq_bridge.py`; they must not query APIs or mutate feature state. QQ-only help assets, rendering diagnostics, and automatic voice replies remain presentation concerns.

Tests compare complete QQ message payloads with pre-refactor snapshots, freeze the original formatting/keyboard helpers, exercise the shared feature rules through both adapters, and verify that a new catalog command needs no separate QQ handler.

## Discord quick start

1. Sign in with Steam at [GOKZ.TOP](https://gokz.top/settings/binding-code) and generate a binding code.
2. Send `/bind code:KZTOP…` to Sakiko. The code is case-sensitive and expires at the time shown on the website. The response is private.
3. Use `/help`, `/mode`, `/profile`, `/kz`, `/pb`, `/pr`, `/wr`, `/rank`, `/daily`, `/server`, `/rate`, or `/comment`.

Each code works once across both platforms. Generate a separate code for each account. QQ accepts `/bind KZTOP…` in groups and private chats. Private chat keeps others from claiming the code first. A fresh code can transfer a binding within the same platform. The bot stores only a digest of a redeemed code and its expiry. Both platforms verify codes with `QQ_BOT_SECRET`.

The bot accepts only 17-digit SteamID64 values for Steam lookups. Each platform has its own bindings, default modes and daily maps. Binding does not modify the website's Discord social links. Discord replies to `/rate` and `/comment` are private. Editing a rating or comment preserves the other fields in the website review. When there is no website review, the bot starts from the player's latest review.

Bot administrators can use `/group_rank` in a QQ group or Discord server to see its top 20 linked members by overall rank. The bot needs access to the member list, including Server Members Intent on Discord. If it cannot read the list, the command returns an error.

In QQ group chats, `/pr` can send one voice compliment per record. Voice compliments are off by default. A bot superuser can type `/compliment on` or `/compliment off` in a group to change its saved setting. Private chats receive the record card only.

Runs worth at least 800 points qualify at any tier, including repeat clears. Below 800 points, only a player's verified first clear of a T6+ map and stage across all modes qualifies. The bot reserves “裸跳” praise for runs with a confirmed teleport count of zero.

## Adapter configuration

Set `GOKZ_TOP_API_URL` to override the API base for all bot features. The default is `https://api.gokz.top/v1`. Set `GOKZ_TOP_WEBSITE_URL` separately for card pages and website links.

Set `QQ_BOTS` and/or `DISCORD_BOTS` and optionally `BOT_PLATFORMS=qq,discord`. Omit `BOT_PLATFORMS` to enable configured accounts automatically. Discord uses native slash commands and does not require Message Content intent. Example (replace the placeholder securely):

```dotenv
BOT_PLATFORMS=qq,discord
DISCORD_BOTS='[{"token":"REPLACE_ME","application_commands":{"*":["*"]}}]'
```

Use a guild ID instead of `"*"` in the inner list to register commands only in a test server. Configure root identities as `qq:<openid>` or `discord:<user-id>` in `SUPERUSERS`; legacy unqualified QQ IDs remain supported. Discord server settings use the guild ID. Buttons are restricted to the invoking user and expire after ten minutes or a restart. Slow commands defer and update the original reply in place, without an extra acknowledgement message. Binding and account-connection errors stay private. `/api` uses green/red status colours; record replies include map images, compact fields, and Discord timestamps. Ban history shows readable reasons, notes, server details, and expiry. Known legacy guild commands are retired after global command sync to prevent duplicate menu entries.

## Deployment and rollback

The existing CI/CD workflow tests and publishes an immutable SHA image, takes a consistent SQLite backup, records the previous image, and waits for QQ and Discord connections on E. Configure the `DISCORD_BOTS` repository secret as a JSON array alongside the existing production secrets. The bot needs View Channel, Send Messages, Embed Links, and Attach Files where it is used.

Each deployment attempt has its own directory under `/opt/qqbot-saki-chan/backups/<sha>/<run-id>-<attempt>/`. The workflow copies any existing database even if the old container is stopped or missing. A fresh installation creates an empty database file. The previous image is recorded only when the old container exists.

The workflow removes `.env.deploy` after deployment, including on failure. To roll back, recreate it from the production secrets with owner-only permissions and select the image recorded in `previous-image.txt`. Stop the bot, restore the matching SQLite backup to the existing database file, start the same Compose service, and delete the temporary environment file. Never remove the database volume.

Run `python -m unittest discover -s tests -p 'test*.py' -v` for regression coverage. `python healthcheck.py` succeeds only when every account on the enabled platforms is connected and each QQ account's command panels have been published and verified.

### Automatic QQ command-panel updates

Every QQ connection, including after deployment and reconnects, publishes the primary command names and Chinese descriptions from `src/plugins/gokz/application/catalog.py`. The sync updates both the managed private/group panels and QQ's legacy default panels (`mp_` IDs), preserving legacy metadata and supplying each panel's current revision. Unrelated custom panels are left alone. Superseded managed panels are removed, and a missing managed panel is recreated.

The bot then reads the panels back and checks their command names and descriptions. QQ is marked healthy only after verification succeeds, so the existing deployment `docker compose up --wait` fails if panel publication fails. Look for `Verified 20 commands across … QQ c2c/group panels` in the bot logs. The QQ client can cache its command picker; close and reopen it after an update.

QQ permits at most 20 entries per panel. Aliases remain valid typed commands but do not consume panel slots. `/daily`, `/ccf`, and `/activity` are listed first. The panel retains the same 20 primary commands as the deployed managed menu. `/api`, `/comment`, `/pw`, and `/feedback` remain available by typing them; `/group_info` is group-specific, and administrative commands are omitted. These exclusions are explicit in `PANEL_EXCLUDED_COMMANDS`. A new public catalog entry is discovered automatically; if the panel exceeds 20 slots, publication fails with a capacity error instead of silently hiding the new command. Review the exclusions when adding a command to a full panel.

The catalog is the source for QQ panel descriptions, shared help text, and Discord slash-command descriptions. QQ's legacy `/help` image is retained; the following table is the complete current command reference.

| Command | Chinese description | QQ panel |
| --- | --- | --- |
| `/daily` | 获取今日开荒与挑战地图 | Yes |
| `/ccf` | 生成常玩服务器时长分布图 | Yes |
| `/activity` | 生成最近365天活跃日历 | Yes |
| `/help` | 查看指令与使用说明 | Yes |
| `/bind` | 绑定 Steam 账号 | Yes |
| `/mode` | 查看或切换默认 KZ 模式 | Yes |
| `/info` | 查看绑定账号与默认模式 | Yes |
| `/profile` | 查看玩家资料与社交链接 | Yes |
| `/kz` | 生成玩家资料卡片 | Yes |
| `/pb` | 查看地图个人最佳与排名 | Yes |
| `/pr` | 查看最近成绩与排名 | Yes |
| `/wr` | 查看地图世界纪录 | Yes |
| `/ban` | 查看玩家封禁记录 | Yes |
| `/rank` | 查看玩家排名与评分 | Yes |
| `/pk` | 对比两位玩家的排名与评分 | Yes |
| `/mp` | 生成地图 PB 进步曲线 | Yes |
| `/server` | 查看服务器列表与实时状态 | Yes |
| `/find` | 按昵称搜索玩家 | Yes |
| `/review` | 查看地图评价与评论 | Yes |
| `/rate` | 为地图评分（1至5星） | Yes |
| `/api` | 查看 GlobalAPI 服务状态 | Typed command |
| `/comment` | 修改已评分地图的留言 | Typed command |
| `/pw` | 查看完美平台数据 | Typed command |
| `/feedback` | 查看反馈与交流群入口 | Typed command |
| `/group_info` | 查看会话 ID 与默认服务器 | Group-specific |
| `/set_server` | 设置群组默认服务器 | Administrator only |
| `/compliment` | 开关本群语音夸奖 | Bot superuser only |
| `/group_rank` | 查看群内已绑定玩家排名 | Administrator only |

> 该机器人支持添加到好友列表私聊命令使用, 机器人会自动同意
> 也可以拉到其他群里使用

### 本地开发

本地默认使用 `ENVIRONMENT=dev`，会合并读取 `.env`、`.env.dev` 与被 Git 忽略的 `.env.dev.local`；后者可配置独立的 QQ 沙盒机器人凭据。

```bash
nb run --reload
```

保存 Python 文件后，NoneBot CLI 会自动重启。生产环境不读取本地 `.env`，而是由部署流程生成并使用 `.env.deploy`。

### 通用指定参数:

- `-q` | `--qid` 指定你想查询的人的QQ号
- `-s` | `--steamid` 指定玩家的 17 位 SteamID64
- `-m` | `--mode` 指定KZ模式 `k, s, v` | `kzt, skz, vnl`
- `-u` | `--update` 重新生成图片。玩家卡片缓存 15 分钟；此参数跳过图片缓存，不会强制同步玩家数据

例:

- > - `/kz -m s` 用 `-m s` 指定生成skz模式的截图
  > - `/kz -q 986668916 -m v` 生成qq号*986668916*用户的VNL模式截图
  > - `/kz -s 76561199022242128 -u` 使用 SteamID64 查询玩家并重新生成截图

### 通用

- `/help` 查看帮助

- `/markdown_test` 发送 QQ 自定义 Markdown 渲染测试消息。

- `/test` 尝试发送带内嵌图片和键盘按钮的 Markdown 消息。

- `/bind <binding-code>` 绑定 Steam 账号。在[绑定码页面](https://gokz.top/settings/binding-code)登录 Steam 并生成绑定码，然后发送 `/bind KZTOP...`。可在群聊中绑定，建议私聊发送，以免被他人抢先使用。绑定码区分大小写，过期时间以网页显示为准。每个绑定码只能使用一次，绑定 QQ 和 Discord 需要分别生成。
- `/info` 查看昵称、SteamID64、默认模式和 QID。可用 `-q` 或 @ 指定已绑定的用户。
- `/mode <mode>` 切换默认模式 例: `/mode skz`
- `/profile` 查看玩家 GOKZ.TOP 资料、Steam 链接，以及已验证的 Bilibili 链接。支持通用的 `-q`、`-s` 参数或 @ 指定其他已绑定用户。

### GOKZ全球

- `/api` | `/API` 直接检查 GlobalAPI 的公开模式接口，显示当前可用状态、响应时间及失败原因。每次查询都会发起新请求，最多等待 10 秒，无需 API 密钥。此结果仅反映机器人到公开接口的可用性，不代表服务器具备全球记录提交资格。

- `/kz` | `/kzgo` 生成 GOKZ.TOP 玩家卡片，包含基本资料、NUB 完成度和技能雷达图。支持 `OVR`、`KZT`、`SKZ`、`VNL`。成功时直接发送卡片，失败时发送错误提示。

- `/pb <map_name>` 查询玩家在某张地图上的 PB，存点和裸跳记录分别显示对应排行榜的排名/总人数。
- `/pr` 查询玩家最新的 PB，默认显示 NUB 排行榜的排名/总人数。排名不可用时显示 `—`。
- `/wr  <map_name>` 查询世界记录

### GOKZ.TOP

- `/rank` | `/排行` 查询玩家的[gokz.top](https://gokz.top/)排名
- `/pk` 与他人进行Rank PK, 需要用 `-q` 或者 `-s` 指定对手
- `/server` 列出可用服务器组；`/server <服务器组或名称>` 查看实时服务器状态，例如 `/server axekz`。别名：`/s`、`/servers`、`/serv`。
- `/group_info` 在群聊中查看群组 ID 与默认服务器组；根用户可用 `/set_server <服务器组>` 为当前群设置默认值，或 `/set_server <群组 ID> <服务器组>` 远程设置。此后直接 `/server` 查询该服务器组。

- `/mp`| `/mapprogress` |`/进度 <map_name>` 使用网站现有的 Run History 图表生成中文图片，显示玩家头像：仅显示有记录的 NUB/PRO；两类都有记录时上下拼接。复用每日最佳 PB、WR Gap 坐标、用时标签和重叠标签省略规则。日期按 UTC+8 显示，需要先部署网站的 `/cards/run-history/:identifier` 卡片页面；QQ 默认传入 `lang=zh-CN`。
- `/daily` | `/每日地图` 为自己抽取挑战旧图和开荒新图。按 UTC 日期保存，当天重复查询会返回相同结果。
- `/ccf [all|recent]` | `/查成分 [all|recent]` 返回服务器组游玩时长环形图卡片。默认 `all` 显示全部记录，`recent` 显示最近365天；`all_time`、`last_year`、`year`、`last_365_days` 为对应别名。可用 `-s <SteamID64>` 指定玩家。按记录用时统计，最多显示12项；超过12个服务器组时保留前11组，其余合并为 Other。网页预览为 `/cards/server-playtime/<SteamID64>?period=all` 或 `?period=recent`，无需登录。QQ 使用现有 Chromium 截取同一页面，需要先部署网站再部署机器人；`GOKZ_TOP_WEBSITE_URL` 可指定本地或预发布网站。旧的 `pb`、`top`、`100h` 和 `last_100_hours` 参数不再接受，因为 API 不提供这些范围的服务器统计。
- `/find <name>` 通过昵称查找玩家(注意这个并不是实时更新)

服务器游玩时长卡片可添加 `&lang=zh-CN` 预览中文标签，或使用 `&lang=en` 查看英文。QQ `/ccf` 默认截取中文版本；服务器名称保留原文。

`/ccf` 和 `/activity` 保持1200 CSS像素宽的横向卡片布局，并使用较大的文字以便手机查看图片。服务器图表与列表左右排列，完整活跃日历保持单行显示，无内部滚动条；窄屏也不会改为纵向布局。

两种卡片均使用主站的主题颜色。QQ 截图在独立浏览器中选择主站的浅色主题；网页预览跟随查看者的主站主题设置，不会更改其已保存的偏好。

- `/activity` | `/活跃` 返回最近365天的活跃日历图片，复用网站资料页的绿色热力图、时长分级和活跃天数统计；使用标准 `PlayerDisplay` 显示玩家。可用 `-s <SteamID64>` 指定玩家。网页预览为 `/cards/activity/<SteamID64>?lang=zh-CN`，英文使用 `?lang=en`。QQ 使用现有 Chromium 截图，需先部署网站页面再部署机器人。Discord 提供对应卡片链接。

### 玩家卡片截图

截图由机器人现有的 Chromium 生成，无需额外服务。机器人访问 `/cards/player/{SteamID64}?scope=OVR&lang=zh-CN`，等待 `data-render-state="ready"` 后截取卡片元素，宽度为 480 CSS 像素，分辨率为 2 倍。卡片不显示站点标识、Steam ID 或网址。

可在机器人环境中设置 `GOKZ_TOP_WEBSITE_URL`，默认值为 `https://gokz.top`；本地和预发布环境可覆盖此地址。先部署网站卡片页面，再部署机器人。

缓存按玩家、模式、语言、布局版本和网站地址区分，有效期为 15 分钟。所有截图指令共用两个浏览器工作线程，最多同时处理和排队 8 个不同的请求。同一卡片的并发请求共用一次渲染。玩家卡片渲染时定期清理过期缓存。渲染失败时发送错误消息和资料链接，不缓存失败结果。


## 数据库升级

机器人仅支持 GOKZ，默认模式为 OVR、KZT、SKZ 或 VNL。使用 `/mode <mode>` 切换模式。

启动时自动执行 Alembic SQLite 迁移，将旧版 Steam ID 转为 SteamID64，保留 GOKZ 默认模式和时间戳。同一平台出现重复绑定或无法识别的 ID 时，迁移会回滚，启动会中止。请核对原始绑定后再重试。升级前请停止机器人并备份 `data/qqbot.sqlite3`。不要同时运行多个机器人实例升级同一个数据库。

### Discord profile, rank, and server layouts

Profile and rank embeds show Steam identity/avatar, compact rating and ranking fields, public links, and profile activity. Profile enrichment uses `/player-social-links/players/{steamid64}` and tolerates optional-section failures. Server embeds show live maps, player slots/rosters, and copyable connection commands, with a link to the complete group list. Warnings are amber, operational errors are red, and `/pr` uses relative Discord timestamps.
