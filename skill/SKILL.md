---
name: x-media-download
description: 把一个 X 账号的全部媒体（含转推原帖）按可复现、可断点、可验收的方式落到本地盘
---

# X 媒体下载

用户给出 `https://x.com/<handle>/all`（或只说账号名）并要求「全部媒体下载到本地」时用本流程。
五段顺序固定：**枚举 → 报账 → 下载 → 回写记录 → 验收**。枚举没跑完不要开始下载，两者不要互相等。

## 0. 开工前先定两件事

1. **下载目录问用户，不要默认。** 惯例是外置盘 `/<卷>/twitter-<YYYYMMDD><批次>`。
   目录一旦定下，本次所有文件只往这里写。
2. **工具与状态放固定目录**：`~/.dsh/plugin-state/x-media-download/`（本插件默认值）。
   不要放 `/tmp`（会被系统清掉），也不要放会被「清空间」扫到的目录——上次工具目录被清空，
   旧进程还挂在已删除的目录上继续跑，日志全丢。

## 1. 枚举（不要点页面按钮，不要滚动页面）

用 `x_media_plan`，它按 Bottom cursor 翻 GraphQL UserTweets，登录态直接取 Chrome 的
`auth_token` + `ct0`（yt-dlp 解密），不自己造登录。

- **必须翻 `/all`**。`/with_replies` 只有本人发的，数量主要在全量时间线。
- **转推取原帖**：读 `retweeted_status_result`，用原帖作者 handle、原推 ID、原帖媒体；
  外层转推本身没有媒体，忽略。
- **补 `/media`**：本人媒体（含置顶）不在 UserTweets 里，单独取一次 UserMedia。
- **到底的判定**：连续 3 页新增为 0，或 Bottom cursor 不再变化，或 `TimelineTerminateTimeline`。
  不要空转到触发限流。
- 主页 `media_tweets` 数 ≠ 能翻出来的条数，这是常态：该字段只算本人媒体，
  `statuses_count` 还含回复，而 `/all` 不含回复，X 的时间线还有回溯上限。

## 2. 报账（下载前必须报给用户）

`x_media_plan` 的 JSON 已包含：帖数 / 有媒体帖数 / 媒体数（图·视频·GIF）/
已在盘数 / 缺口数 / 体积估算 / 可用空间。**装不下就停下让用户选**（只下图、只下短视频、
换盘），不要自己决定。跑起来后不要清用户其它目录凑空间。

## 3. 下载

`x_media_download`：

- 命名 `@原作者_推文ID_序号.ext`（转推写原帖作者与原推 ID），与页面油猴下载器一致。
- **判重按「推文ID+序号」**，不要按整个文件名——作者改名后文件名会变，按文件名判重会重下
  一份（同名不同 handle）。`xma.py download` 已按这个规则扫目标目录。
- 串行单线程；文件间 2.5~6s；每 40 个歇 30~90s；单文件失败等 5~12s 再试，最多 3 次。
- **先写 `.part` 再 rename**。外置盘会短暂掉线，直接写目标名会出现「改名前文件消失」的假失败。
- 图片取 `?name=orig`，扩展名跟 `media_url_https` 走（不要硬套 `format=jpg`，PNG 截图会被重编码）。
- 视频取 bitrate 最高的 mp4；GIF 也存成 mp4。
- **外链卡片图也算媒体**：帖子本身没有图/视频、只带一张 link card（典型是导流到 Patreon、
  YouTube 的帖）时，取 `photo_image_full_size_original`（缺失再退 `thumbnail_image_original`），
  `kind=card`，扩展名跟 `?format=` 走，命名同规则（序号从 1）。只在该帖没有推文媒体时才取，
  避免同一帖下两份。理由：页面上的油猴脚本只认 `pbs.twimg.com/media/` 与 `<video>`，
  这类帖的按钮永远蓝，用户会当成「你漏了」。
- 老状态升级：旧版本枚举时没算卡片图，重跑 `plan`（必要时加 `--refresh`）会把已存记录里
  「零媒体但其实有卡片图」的那几条就地补上，不需要删状态重来。
- 429：按 `x-rate-limit-reset` 退避，再叠 20~60s 抖动。**401/403 要分来源**：
  `x.com` 的 401/403 = 登录态失效，立刻停；`video.twimg.com` / `pbs.twimg.com` 的 403
  = 该资源源端不可取，记失败继续下一个。

## 4. 回写油猴记录（不改脚本源码，只注入记录）

页面按钮由用户的油猴脚本控制，状态读 `xmd_records_v1`（localStorage + 油猴存储双写、读取取并集）。
不写记录，按钮一直显示「下载本条媒体」，用户下次会以为没下过又下一遍。

1. `x_media_records --dest <目录>` 从磁盘文件名反推记录：
   `{tweetId, handle, kind:"post", files:[{name,bytes}], savedAt, source:"browser"}`，
   一条推文一条（多文件合并），`savedAt` 取文件 mtime，只用于显示时间。
2. `x_media_inject --records ... --url-contains <handle>` 分块写入（默认 70 条/批），
   用 `document.title` 回读「本批新增 / 库内总数」自检。
3. **注入需要至少一个已登录的 X 标签页**（不一定是这个账号的：localStorage 同源共享，
   找不到该账号页面时会退回到任意 X 标签页）。用户正在用浏览器时先问什么时候方便，不要抢窗口。
4. 注入完刷新页面，脚本会重绘成绿色 `✓ 已下载（点击可重新下载）`。

注入方式：用 AppleScript 对目标标签执行 `execute javascript`（`x_media_inject` 已封装）。
不必走地址栏 `javascript:`——那是没有 AppleScript 时的退路，而且 Chrome 会剥掉直接粘贴的前缀。

## 5. 验收

- `x_media_verify --dest <目录>`：ffprobe 看视频时长/编码/分辨率，sips 看图片尺寸；坏文件应为 0。
- 刷新页面后抽查十几条：工作按钮应全是 ✓。**转推外层那个按钮始终是蓝的**（脚本对转推外层
  的老问题，点了也下不了），不是本次没写记录；旁边别的插件（Media Harvest）的蓝按钮同样不认这份记录。
- 记录条数 = 磁盘推文数（同一账号内）；失败清单要有文件名、错误、补漏轮是否补上。

## 坑清单（都是真踩过的）

| 症状 | 真因 | 做法 |
|---|---|---|
| GraphQL 404 / `Query not found` | queryId 随 X 发版轮换 | 不要猜前缀；`xma.py discover`、`XMA_QUERY_IDS` 覆盖，或从 DevTools Network 抄 |
| 401/403 就整体停下 | 把 CDN 的 403 当成登录失效 | 只有 `x.com` 的 401/403 才停；twimg 的 403 记单文件失败 |
| 明明下过又下一遍 | 作者改名，文件名不同 | 判重按「推文ID+序号」，不是整个文件名 |
| 少了一条置顶帖 | 置顶不在 UserTweets 时间线里 | 补 UserMedia，或按 id 单独取 `TweetResultByRestId` |
| 翻到底但数量远小于 statuses | `/all` 不含回复，X 时间线还有回溯上限 | 先报账说明差距；本人媒体用 `/media` 补齐 |
| 外置盘「改名前文件消失」 | 直接写目标名，盘短暂掉线 | 先写 `.part`，落盘 fsync 后再 rename |
| 图片变成 JPEG、透明丢失 | 硬写 `format=jpg` | 只加 `name=orig`，扩展名跟原 URL |
| 只有外链卡片图的帖子，按钮永远蓝 | 卡片图不是推文媒体，油猴脚本只认 `pbs.twimg.com/media/` | 插件把 `kind=card` 一并枚举下载并写记录；页面脚本仍不认，别指望点它能下 |
| 记录写了但页面还是蓝按钮 | 只写了 localStorage 没刷新，或 id 取错 | 刷新；确认记录 key 是推文 ID 且 `kind:"post"` |
| 注入时窗口被抢走 | 直接激活标签页 | 先问用户；或注入到后台标签（不 activate） |
| 枚举跑一半 429 全废 | 没读 reset、没存游标 | 每页落盘 state；429 按 reset 退避后再续 |
| 工具目录被清空、进程还挂着 | 放在 /tmp 或清理目录 | 固定放 `~/.dsh/plugin-state/...` |

## 不要做

- 不要点页面上的下载按钮或滚动页面来「枚举」——慢、易漏、还烧限流额度。
- 不要为了凑空间删用户其它目录，尤其别动正在跑的工作目录。
- 不要在记录里写脏 ID（非 `^\d{6,25}$`），否则页面永远对不上。
- 不要改油猴脚本源码；只注入记录。
