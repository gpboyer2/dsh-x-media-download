# dsh-x-media-download

把 **X（推特）账号的全部媒体**下载到本地：按 `/all` 游标翻完整条时间线（转推落到原帖）、
补上本人 `/media`，串行下载缺口，回写页面油猴脚本的记录表，最后用 ffprobe / sips 验收。

这是把一个真实跑过的作业流程（1688 条 statuses、852 个媒体、13 个新文件、1 个源端 403）
连同**踩过的坑**一起固化下来的插件：规范在 `skill/SKILL.md`，机械动作在 `scripts/xma.py`，
模型通过 5 个工具驱动它。

> 只读你自己的登录态，cookie 不出本机。不点页面按钮、不滚页面。

## 它解决什么

手工点页面下载一个账号的媒体，会遇到一串固定的坑：转推的外层按钮点了没用、置顶帖不在时间线里、
翻到底却发现数量远小于主页显示、作者改名后判重失效、外置盘掉线导致「改名前文件消失」、
429 一来整轮白跑、下完不写记录下次又下一遍。

本插件把这些问题按「枚举 → 报账 → 下载 → 回写记录 → 验收」五段固定下来，并给出可断点续跑的实现。

媒体的范围包括：推文自带的图、视频、GIF，以及**只有外链卡片（link card）的帖子上的那张卡片原图**
（`kind=card`）。后者页面上的油猴脚本不认，按钮会一直是蓝的，所以由插件补上并写进记录。

## 安装

```bash
dsh plugin --profile desktop add github:gpboyer2/dsh-x-media-download
```

装完重启 Harness。仓库自带 `cordis.patch.yml` 与 `dsh.bundle` 声明，按 profile 插件流程组合即可。

本地开发时也可以直接链接：

```bash
dsh plugin --profile desktop add link:$HOME/Desktop/Project/dsh-x-media-download
```

### 运行环境

| 依赖 | 用途 | 缺失时 |
|---|---|---|
| `python3`（3.9+）+ `yt-dlp` | 解密 Chrome 里的 X 登录态（`auth_token` / `ct0`） | 工具会报错并提示装 `yt-dlp`，或改用 `--cookies-file` |
| `ffprobe` / `sips` | 只在校验时用 | `x_media_verify` 不可用，其余照常 |
| macOS + Google Chrome | 只有 `x_media_inject`（回写记录）需要 | 其余动作在 Linux 上也能跑 |

插件会自动在 `python3`、`/opt/homebrew/bin/python3`、`/usr/bin/python3` 里挑一个能
`import yt_dlp` 的解释器；也可以用配置项 `python` 或环境变量 `XMA_PYTHON` 指定。

> `link:` 安装时 pnpm 会提示 peerDependency `@deepseek-ai/cordis` 未解析。这是预期的：
> 插件不 import 任何 `@deepseek-ai/*` 运行时包（工具定义用宿主 registry 直接接受的
> JSON Schema 形态），peer 只是元数据。

## 设置页

**设置 → X 媒体下载** 是一张能直接用的表单，两个必填参数：

| 参数 | 例子 |
|---|---|
| 账号主页链接 | `https://x.com/xuanbaoer9178/all` |
| 下载目录 | `/Volumes/Twitter/twitter-2026121301` |

还有一个勾选项「相同图片只保留一份」：同一张图被多条推文发过（不同推文 ID、字节完全相同）时，
只留最早那份，后来的推文在记录里指向它 —— 页面照样是 ✓，磁盘上不再堆同样的小图。

点「开始下载」后，宿主在后台串行跑四步：枚举（`/all` + 本人 `/media`）→ 串行下载缺口 →
生成记录表 → 写进已打开的 X 标签页（`xmd_records_v1`）。没开标签页就跳过注入，
页面上点「写入页面记录」补一次即可；写完刷新 X 页面，按钮才变 ✓。页面实时显示阶段、已枚举帖数/媒体数、记录数/失败数，以及最近
十几行日志；随时可以「停止」。两个参数会记住，下次打开自动回填。

数据面是两条宿主路由（走 `connection.fetch`，不开新端口）：
`/api/x-media-download/status`、`/api/x-media-download/run`、`/api/x-media-download/stop`。

## 五个工具

| 工具 | 做什么 | 会不会写文件 |
|---|---|---|
| `x_media_plan` | 枚举 `/all`（含转推原帖）+ 本人 `/media`，报帖数/媒体数/已在盘/缺口/体积估算/可用空间 | 只写状态目录 |
| `x_media_download` | 串行下载缺口：`.part` 后改名、2.5~6s 间隔、每 40 个歇 30~90s、429 退避、低空间暂停 | 写目标目录 |
| `x_media_records` | 从 `@作者_推文ID_序号.ext` 反推 `xmd_records_v1` 记录表 | 写一个 JSON |
| `x_media_verify` | ffprobe / sips 抽查，返回坏文件清单 | 不写 |
| `x_media_inject` | 把记录表分块写进已打开的 X 标签页（AppleScript），回读写入条数 | 改页面 localStorage |

典型用法（模型侧）：

```text
x_media_plan   { handle: "https://x.com/someone/all", dest: "/Volumes/Twitter/twitter-2026121301",
                 scan: ["/Volumes/Twitter/twitter-2026121201"] }
x_media_download { dest: "/Volumes/Twitter/twitter-2026121301" }
x_media_records  { dest: "/Volumes/Twitter/twitter-2026121301" }
x_media_verify   { dest: "/Volumes/Twitter/twitter-2026121301" }
x_media_inject   { records: "~/.dsh/plugin-state/x-media-download/records.json",
                   urlContains: "someone/all" }
```

命令行等价物（同一个脚本，可脱离 DSH 单独跑）：

```bash
python3 scripts/xma.py plan someone --dest /Volumes/Twitter/twitter-2026121301
python3 scripts/xma.py download --dest /Volumes/Twitter/twitter-2026121301
python3 scripts/xma.py records --dest /Volumes/Twitter/twitter-2026121301
python3 scripts/xma.py verify --dest /Volumes/Twitter/twitter-2026121301
python3 scripts/xma.py inject --records ~/.dsh/plugin-state/x-media-download/records.json \
        --url-contains someone/all
```

## 技能

插件注册了一个运行时技能 `x-media-download`，模型在遇到「把这个账号的媒体全下下来」时按需加载。
正文就是整套作业规范与踩坑清单（[`skill/SKILL.md`](skill/SKILL.md)），包括：

- 为什么必须翻 `/all`、为什么 `/with_replies` 不够、`media_tweets` 为什么对不上；
- 转推怎么落到原帖（作者 + 推文 ID + 媒体），外层按钮为什么点了没用；
- 命名与判重为什么必须按「推文ID+序号」而不是整个文件名；
- 429 / 401 / 403 三种失败怎么区分（CDN 的 403 不是登录失效）；
- 记录表结构、注入方式与刷新时机；
- 磁盘余量、`.part`、状态目录为什么不能放 `/tmp`。

## 踩坑清单（摘要）

| 症状 | 真因 | 做法 |
|---|---|---|
| GraphQL 404 `Query not found` | queryId 随发版轮换 | `xma.py discover` / `XMA_QUERY_IDS` 覆盖 / DevTools 抄 |
| 一遇 403 就整体停下 | 把 CDN 的 403 当登录失效 | 只有 `x.com` 的 401/403 才停 |
| 下过的又下一遍 | 作者改名，文件名变了 | 判重按「推文ID+序号」 |
| 少一条置顶帖 | 置顶不在 UserTweets 时间线 | 补 `/media` 或按 id 单取 |
| 翻到底但数量远小于 statuses | `/all` 不含回复 + 时间线回溯上限 | 先报账说明差距，别硬翻 |
| 改名前文件消失 | 直接写目标名，盘掉线 | 先 `.part`，fsync 后 rename |
| 图片透明丢失 | 硬写 `format=jpg` | 只加 `name=orig` |
| 只有外链卡片图的帖按钮永远蓝 | 卡片图不是推文媒体，油猴脚本不认 | 插件把 `kind=card` 一并下并写记录 |
| 记录写了页面还是蓝按钮 | 没刷新 / id 取错 | 刷新；确认是推文 ID 且 `kind:"post"` |

完整表见 `skill/SKILL.md`。

## 配置

```yaml
- insert:
    - id: x-media-download
      name: dsh-x-media-download
      config:
        python: ""                                            # 留空自动挑
        stateDir: ~/.dsh/plugin-state/x-media-download          # 游标 / 已枚举 / 失败清单
        timeoutMs: 3600000                                     # 单次 CLI 超时
        registerSkill: true                                    # 关掉后不再出现在技能列表，工具照常
```

## 隐私与安全

- 只读取本机 Chrome 里 `x.com` 的 `auth_token` / `ct0`，不落盘、不外发；所有请求都打向 `x.com`。
- 不修改油猴脚本源码，只注入记录；不改站点以外的任何东西。
- 状态目录之外不写文件；下载只写你指定的目标目录。

## 开发

```bash
node --test test/*.test.mjs      # 纯函数 + CLI 冒烟
python3 scripts/xma.py --help
```

结构（按职责分层，公共逻辑在 `lib/utils` 与 `scripts/xmalib`，不散落在入口文件里）：

```
index.js                 装配层：读配置 → 注册技能 / 工具 / 设置页路由
lib/config.js            默认配置
lib/meta.js              包内路径（CLI、技能文件）与版本
lib/utils/paths.js       ~ 与相对路径展开
lib/utils/json.js        原子读写 JSON、非空行数
lib/utils/target.js      账号链接 → handle、两个必填参数校验
lib/cli/args.js          参数 → xma.py 命令行
lib/cli/python.js        跑子进程、挑带 yt-dlp 的解释器
lib/state/summary.js     状态目录摘要、status 响应
lib/task/state.js        任务状态、日志缓冲、账号目录推断、进度与快照（纯函数）
lib/task/steps.js        流水线步骤表（harvest 为可选步骤）
lib/task/runner.js       编排：spawn、串行调度、停止、注入重试
lib/http/routes.js       设置页的 5 条路由
lib/tools/schemas.js     5 个工具的参数 schema
lib/tools/register.js    5 个工具的注册
lib/skill.js             运行时技能
client.js                浏览器 bundle（由 scripts/build-client.mjs 生成）
src/client/*.js          客户端源码：config / format / styles / api / components / bootstrap
scripts/xma.py           CLI 入口（只转发 xmalib.cli.main）
scripts/xmalib/cli.py    argparse、--emit-cookies、统一异常出口
scripts/xmalib/commands/ 子命令包：enumerate / harvest / download / records / verify / inject / dedupe / discover
scripts/xmalib/shell.py  找标签页、执行 JS（AppleScript 公共层）
scripts/xmalib/          Python 公共库：const / errors / model / store / net / media
skill/SKILL.md           作业规范与踩坑清单（模型加载的正文）
```

改客户端逻辑改 `src/client/*.js`，然后 `npm run build:client` 重新生成 `client.js`；CI 会校验两者同步。

## 已知限制

- `inject` 依赖 macOS 的 AppleScript，且需要目标 X 标签页已登录。
- GraphQL queryId 会随 X 发版轮换；表内是本次实测值，失效时按提示刷新。
- `/all` 有回溯上限：更早的转推可能拿不到，`plan` 会把差距如实报出来。
- 只下载媒体，不抓正文、不抓评论。

## License

MITNC-1.0（MIT + NO CLAUDE）—— 见 [LICENSE](LICENSE)。
