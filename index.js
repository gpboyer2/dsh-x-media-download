/**
 * dsh-x-media-download — 把一个 X 账号的全部媒体，按可复现、可断点、可验收的方式
 * 落到本地盘上。
 *
 * 插件做两件事：
 *
 *   1. 注册一个运行时技能 `x-media-download`：整套作业规范（枚举 / 下载 / 磁盘 /
 *      记录回写 / 验收）与踩过的坑，模型按需加载，不必每次重讲。
 *   2. 注册 5 个工具，直接驱动随包分发的 `scripts/xma.py`：
 *        x_media_plan      枚举 + 报缺口（不下载）
 *        x_media_download  串行下载缺口
 *        x_media_records   从磁盘文件名反推油猴记录表
 *        x_media_verify    ffprobe / sips 抽查
 *        x_media_inject    把记录写进已打开的 X 标签（macOS）
 *
 * 设计约束（与 dsh-finish-line 一致，link 安装最稳）：
 *   - 不 import 任何 `@deepseek-ai/*` 运行时包，只用 ctx 注入的宿主服务与
 *     Node 内置模块；工具定义用宿主 registry 直接接受的 JSON Schema 形态。
 *   - 状态只写 `~/.dsh/plugin-state/x-media-download/`，绝不落 /tmp。
 *
 * @module dsh-x-media-download
 */

import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { execFile, spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'

/** 插件 id，需与 cordis.patch.yml 的 id 一致。 */
export const name = 'x-media-download'

/** 依赖的宿主服务。 */
export const inject = ['tools', 'skills']

const PLUGIN_DIR = path.dirname(fileURLToPath(import.meta.url))
const CLI = path.join(PLUGIN_DIR, 'scripts', 'xma.py')
const SKILL_FILE = path.join(PLUGIN_DIR, 'skill', 'SKILL.md')

/** 默认配置。 */
export const DEFAULTS = {
  /** Python 解释器；留空则自动挑一个能 import yt_dlp 的。 */
  python: '',
  /** 状态目录（游标、已枚举推文、失败清单）。 */
  stateDir: '~/.dsh/plugin-state/x-media-download',
  /** 单次 CLI 调用的超时；枚举一整条时间线可能跑十几分钟。 */
  timeoutMs: 3_600_000,
  /** 是否把作业规范注册成运行时技能（关掉后模型仍可用工具，但不再出现在技能列表）。 */
  registerSkill: true,
  /** 相同内容的图片只保留一份（同一张图被多条推文发过时）。 */
  dedupeContent: true,
}

const PLAN_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    handle: { type: 'string', required: true, description: '账号 handle、@handle 或 https://x.com/<handle>/all' },
    dest: { type: 'string', required: true, description: '下载目标目录（外置盘请写绝对路径）' },
    state: { type: 'string', description: '状态目录，默认 ~/.dsh/plugin-state/x-media-download' },
    scan: { type: 'array', items: { type: 'string' }, description: '额外视为“已下载”的目录，可多个' },
    maxPages: { type: 'integer', description: '最多翻几页，0 = 翻到底' },
    refresh: { type: 'boolean', description: '已翻到底后仍从最新重翻一遍' },
  },
}

const DOWNLOAD_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    dest: { type: 'string', required: true, description: '下载目标目录' },
    state: { type: 'string', description: '状态目录' },
    skipIdsFile: { type: 'string', description: '已下载推文 id 清单（一行一个），这些整条跳过' },
    minFreeGb: { type: 'number', description: '可用空间低于此值就暂停，默认 15' },
  },
}

const RECORDS_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    dest: { type: 'string', required: true, description: '要反推记录的目录' },
    out: { type: 'string', description: '记录 JSON 落盘路径' },
  },
}

const VERIFY_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    dest: { type: 'string', required: true, description: '要抽查的目录' },
    sample: { type: 'integer', description: '视频/图片各抽几个，默认 8' },
  },
}

const INJECT_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    records: { type: 'string', required: true, description: 'records 子命令产出的 JSON' },
    urlContains: { type: 'string', required: true, description: '目标标签页 URL 里的一段，如账号名' },
    chunk: { type: 'integer', description: '每批注入多少条，默认 70' },
  },
}

/** 展开 ~ 与相对路径。 */
export function expandHome(input, cwd = process.cwd()) {
  if (!input) return input
  let out = String(input)
  if (out === '~') return os.homedir()
  if (out.startsWith('~/')) out = path.join(os.homedir(), out.slice(2))
  return path.isAbsolute(out) ? out : path.resolve(cwd, out)
}

/** 从 handle / @handle / 主页 URL 里取出 handle（与 xma.py 的 parse_target 对齐）。 */
export function parseHandle(input) {
  const text = String(input || '').trim()
  if (!text) throw new Error('handle is required')
  const status = text.match(/(?:x|twitter)\.com\/([^/]+)\/status\/(\d+)/)
  if (status) return status[1]
  if (text.includes('x.com/') || text.includes('twitter.com/')) {
    const tail = text.split('://').pop().split('/').slice(1).join('/')
    return tail.split('/')[0].split('?')[0].replace(/^@/, '')
  }
  return text.replace(/^@/, '')
}

/** 组 `xma.py plan` 的参数。 */
export function planArgs(args, config = DEFAULTS) {
  const out = ['plan', parseHandle(args.handle)]
  out.push('--state', expandHome(args.state || config.stateDir))
  out.push('--dest', expandHome(args.dest))
  for (const dir of args.scan || []) out.push('--scan', expandHome(dir))
  if (args.maxPages) out.push('--max-pages', String(args.maxPages))
  if (args.refresh) out.push('--refresh')
  return out
}

/** 组 `xma.py download` 的参数。 */
export function downloadArgs(args, config = DEFAULTS) {
  const out = ['download', '--state', expandHome(args.state || config.stateDir), '--dest', expandHome(args.dest)]
  if (args.skipIdsFile) out.push('--skip-ids', expandHome(args.skipIdsFile))
  if (args.minFreeGb != null) out.push('--min-free-gb', String(args.minFreeGb))
  return out
}

/** 组 `xma.py records` 的参数。 */
export function recordsArgs(args, config = DEFAULTS) {
  const out = ['records', '--dest', expandHome(args.dest)]
  out.push('--out', expandHome(args.out || path.join(expandHome(config.stateDir), 'records.json')))
  return out
}

/** 组 `xma.py verify` 的参数。 */
export function verifyArgs(args) {
  const out = ['verify', '--dest', expandHome(args.dest)]
  if (args.sample) out.push('--sample', String(args.sample))
  return out
}

/** 组 `xma.py inject` 的参数。 */
export function injectArgs(args) {
  const out = ['inject', '--records', expandHome(args.records), '--url-contains', args.urlContains]
  if (args.chunk) out.push('--chunk', String(args.chunk))
  return out
}

/**
 * 跑一条子进程并把 stdout 作为结果返回；失败时把 stderr 尾巴抛给模型。
 * @param {string} python
 * @param {string[]} argv
 * @param {{timeoutMs?: number, signal?: AbortSignal}} options
 * @returns {Promise<string>}
 */
export function runCli(python, argv, options = {}) {
  return new Promise((resolve, reject) => {
    execFile(
      python,
      [CLI, ...argv],
      {
        cwd: PLUGIN_DIR,
        timeout: options.timeoutMs ?? DEFAULTS.timeoutMs,
        maxBuffer: 16 * 1024 * 1024,
        signal: options.signal,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      },
      (error, stdout, stderr) => {
        if (error) {
          const tail = String(stderr || error.message || '').trim().split('\n').slice(-12).join('\n')
          reject(new Error(`xma.py ${argv[0]} failed: ${tail}`))
          return
        }
        resolve(String(stdout || '').trim())
      },
    )
  })
}

/**
 * 挑一个能 `import yt_dlp` 的解释器（读浏览器 cookie 依赖它）。
 * 系统 python3 常常没有，Homebrew 的有；结果缓存。
 */
export function createPythonResolver(config = DEFAULTS) {
  let cached = null
  const candidates = () => [
    config.python,
    process.env.XMA_PYTHON,
    'python3',
    '/opt/homebrew/bin/python3',
    '/usr/local/bin/python3',
    '/usr/bin/python3',
  ].filter(Boolean)
  return async function resolvePython() {
    if (cached) return cached
    for (const candidate of [...new Set(candidates())]) {
      const ok = await new Promise(resolve => {
        execFile(candidate, ['-c', 'import yt_dlp, sys; print(sys.version_info[0])'], { timeout: 20_000 },
          error => resolve(!error))
      })
      if (ok) {
        cached = candidate
        return candidate
      }
    }
    throw new Error(
      'no python3 with yt-dlp found: install it (python3 -m pip install -U yt-dlp) ' +
      'or set the plugin config `python` / env XMA_PYTHON',
    )
  }
}

/** 读技能正文；文件缺失就是安装损坏，不静默兜底。 */
export function readSkill() {
  return fs.readFileSync(SKILL_FILE, 'utf8')
}

/** 设置页用的 HTTP 路由（Host 侧注册，客户端 fetch 同名路径）。 */
export const STATUS_PATH = '/api/x-media-download/status'
export const RUN_PATH = '/api/x-media-download/run'
export const STOP_PATH = '/api/x-media-download/stop'
export const INJECT_PATH = '/api/x-media-download/inject'
export const REVEAL_PATH = '/api/x-media-download/reveal'

function countLines(file) {
  try {
    return fs.readFileSync(file, 'utf8').split('\n').filter(line => line.trim()).length
  } catch {
    return 0
  }
}

function loadJson(file) {
  return readJson(file)
}

function saveJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true })
  const tmp = file + '.tmp'
  fs.writeFileSync(tmp, JSON.stringify(value, null, 2), 'utf8')
  fs.renameSync(tmp, file)
}

function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'))
  } catch {
    return null
  }
}

/**
 * 状态目录的只读摘要：设置页拿它渲染「上次枚举到哪、还剩多少失败」。
 * 目录不存在时各项为 null，不抛错。
 */
export function summarizeState(stateDir) {
  const dir = expandHome(stateDir)
  const state = readJson(path.join(dir, 'state.json')) || {}
  const records = readJson(path.join(dir, 'records.json'))
  let updatedAt = null
  try {
    updatedAt = fs.statSync(path.join(dir, 'state.json')).mtimeMs
  } catch {
    updatedAt = null
  }
  return {
    stateDir: dir,
    exists: Boolean(state.user_id || fs.existsSync(dir)),
    handle: state.handle || null,
    tweets: countLines(path.join(dir, 'tweets.jsonl')) || state.tweets || null,
    media: state.media ?? null,
    pages: state.pages ?? null,
    done: Boolean(state.done),
    failures: countLines(path.join(dir, 'failures.jsonl')),
    records: records ? Object.keys(records).length : null,
    updatedAt,
  }
}

/** 组装 status 响应（纯函数，便于测试）。 */
export function buildStatusPayload({ stateDir, python, version, tools, skill, task, form }) {
  return {
    name: 'dsh-x-media-download',
    version: version || null,
    python: python || null,
    stateDir: expandHome(stateDir),
    skill: Boolean(skill),
    tools: tools || [],
    summary: summarizeState(stateDir),
    task: task || { phase: 'idle', log: [] },
    form: form || { url: '', dest: '' },
  }
}

function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8' },
  })
}

/** 包版本，给设置页显示。 */
function packageVersion() {
  try {
    return JSON.parse(fs.readFileSync(path.join(PLUGIN_DIR, 'package.json'), 'utf8')).version || null
  } catch {
    return null
  }
}


/**
 * 校验设置页的两个必填参数：账号主页链接 + 下载目录。
 * @returns {{handle: string, url: string, dest: string}}
 */
export function validateRunInput(url, dest) {
  const rawUrl = String(url || '').trim()
  const rawDest = String(dest || '').trim()
  if (!rawUrl) throw new Error('账号主页链接必填，例如 https://x.com/name/all')
  if (!rawDest) throw new Error('下载目录必填，例如 /Volumes/Twitter/twitter-2026121301')
  const handle = parseHandle(rawUrl)
  if (!/^[A-Za-z0-9_]{1,15}$/.test(handle)) {
    throw new Error('账号主页链接看起来不对：形如 https://x.com/<账号>/all 或直接写账号名')
  }
  if (!rawDest.startsWith('/') && !rawDest.startsWith('~')) {
    throw new Error('下载目录要写绝对路径（或 ~/ 开头）')
  }
  const dir = expandHome(rawDest)
  if (!path.isAbsolute(dir)) throw new Error('下载目录要写绝对路径（或 ~/ 开头）')
  if (dir === '/' || dir === os.homedir()) throw new Error('别把根目录或家目录当下载目录')
  return { handle, url: rawUrl, dest: dir }
}

/**
 * 设置页背后的任务：plan → download → records，串行、单实例、可停。
 * 状态只活在宿主进程里，进度来自子进程输出；持久化只写 ui.json（表单回填）。
 */
export function createTaskRunner({ settings, resolvePython, spawnImpl = spawn }) {
  const dir = () => expandHome(settings.stateDir)
  const uiFile = () => path.join(dir(), 'ui.json')
  const state = {
    phase: 'idle', url: '', dest: '', handle: '', accountDir: '', dedupe: true,
    startedAt: null, finishedAt: null, exitCode: null, error: '',
    lines: [], child: null, stopped: false,
  }

  const push = (line) => {
    if (!line) return
    state.lines.push(line)
    if (state.lines.length > 400) state.lines.splice(0, state.lines.length - 400)
  }

  function form() {
    const saved = loadJson(uiFile()) || {}
    return {
      url: saved.url || state.url || '',
      dest: saved.dest || state.dest || '',
      dedupe: saved.dedupe === undefined ? settings.dedupeContent !== false : Boolean(saved.dedupe),
    }
  }

  function snapshot() {
    return {
      phase: state.phase,
      url: state.url,
      dest: state.dest,
      handle: state.handle,
      stateDir: state.accountDir || dir(),
      startedAt: state.startedAt,
      finishedAt: state.finishedAt,
      exitCode: state.exitCode,
      error: state.error,
      running: Boolean(state.child),
      log: state.lines.slice(-40),
    }
  }

  function runStep(phase, argv, python) {
    state.phase = phase
    push(`$ xma.py ${argv.join(' ')}`)
    return new Promise((resolve) => {
      const child = spawnImpl(python, [CLI, ...argv], {
        cwd: PLUGIN_DIR,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      })
      state.child = child
      const pipe = (stream) => {
        let buffer = ''
        stream.setEncoding('utf8')
        stream.on('data', (chunk) => {
          buffer += chunk
          const parts = buffer.split('\n')
          buffer = parts.pop() || ''
          for (const line of parts) push(line)
        })
        stream.on('end', () => { if (buffer) push(buffer) })
      }
      pipe(child.stdout)
      pipe(child.stderr)
      child.on('error', (error) => {
        push(`启动失败：${error.message}`)
        state.child = null
        state.exitCode = -1
        resolve(-1)
      })
      child.on('close', (code, signal) => {
        state.child = null
        state.exitCode = code
        if (signal) push(`进程被信号 ${signal} 结束`)
        resolve(code == null ? -1 : code)
      })
    })
  }

  async function run(url, dest) {
    try {
      const python = await resolvePython()
      // 每个账号一个状态子目录：游标/已枚举推文不能跨账号混在一起
      const accountDir = state.accountDir
      const steps = [
        ['plan', ['plan', state.handle, '--dest', dest, '--state', accountDir]],
      ]
      if (state.dedupe) {
        // 先合并目录里已有的相同图片，再下载，避免边下边判重
        steps.push(['dedupe', ['dedupe', '--dest', dest, '--state', accountDir, '--apply']])
      }
      steps.push(['download', ['download', '--dest', dest, '--state', accountDir]
        .concat(state.dedupe ? ['--dedupe-content'] : [])])
      steps.push(['records', ['records', '--dest', dest, '--state', accountDir,
        '--out', path.join(accountDir, 'records.json')]])
      // 最后一步把记录写进已打开的 X 标签页；没开标签页就跳过，不算失败
      steps.push(['inject', ['inject', '--records', path.join(accountDir, 'records.json'),
        '--url-contains', `/${state.handle}/`, '--allow-missing']])
      for (const [phase, argv] of steps) {
        if (state.stopped) break
        const code = await runStep(phase, argv, python)
        if (state.stopped) break
        if (code !== 0) {
          state.phase = 'error'
          state.error = `${phase} 失败（退出码 ${code}），看下面的日志`
          state.finishedAt = Date.now()
          return
        }
      }
      if (state.stopped) {
        state.phase = 'stopped'
      } else {
        state.phase = 'done'
      }
      state.finishedAt = Date.now()
    } catch (error) {
      state.phase = 'error'
      state.error = String(error?.message || error)
      state.finishedAt = Date.now()
    }
  }

  return {
    form,
    snapshot,
    start(url, dest, options = {}) {
      if (state.child) throw new Error('已经有一个任务在跑，先等它结束或点停止')
      const input = validateRunInput(url, dest)
      state.dedupe = options.dedupe === undefined ? settings.dedupeContent !== false : Boolean(options.dedupe)
      state.phase = 'plan'
      state.url = input.url
      state.dest = input.dest
      state.handle = input.handle
      state.accountDir = path.join(dir(), input.handle)
      state.startedAt = Date.now()
      state.finishedAt = null
      state.exitCode = null
      state.error = ''
      state.stopped = false
      state.lines = []
      fs.mkdirSync(dir(), { recursive: true })
      fs.mkdirSync(state.accountDir, { recursive: true })
      saveJson(uiFile(), { url: input.url, dest: input.dest, dedupe: state.dedupe })
      run(input.url, input.dest)
      return { started: true, handle: input.handle, dest: input.dest, dedupe: state.dedupe }
    },
    async inject(handle) {
      const target = String(handle || state.handle || '').trim()
      if (!/^[A-Za-z0-9_]{1,15}$/.test(target)) throw new Error('先跑一次，或指定账号')
      const python = await resolvePython()
      const records = path.join(dir(), target, 'records.json')
      if (!fs.existsSync(records)) throw new Error(`没有找到 ${target} 的记录文件，先跑一次下载`)
      const code = await runStep('inject', ['inject', '--records', records,
        '--url-contains', `/${target}/`, '--allow-missing'], python)
      const tail = state.lines.slice(-3).join(' ')
      if (code !== 0) throw new Error(`写入失败（退出码 ${code}）：${tail}`)
      state.phase = 'done'
      state.finishedAt = Date.now()
      return { ok: true, handle: target, records, detail: tail }
    },
    stop() {
      if (!state.child) return { stopped: false, phase: state.phase }
      state.stopped = true
      push('收到停止请求，正在结束当前步骤…')
      try {
        state.child.kill('SIGTERM')
      } catch {
        /* 进程可能已经退出 */
      }
      return { stopped: true, phase: state.phase }
    },
  }
}

/**
 * @param {import('@deepseek-ai/cordis').Context} ctx
 * @param {Partial<typeof DEFAULTS>} config
 */
export function apply(ctx, config = {}) {
  const settings = { ...DEFAULTS, ...config }
  const resolvePython = createPythonResolver(settings)

  if (settings.registerSkill) ctx.skills.register({
    name: 'x-media-download',
    description:
      '把 X 账号的全部媒体（含转推原帖）枚举并下载到本地：/all 游标翻页、原推命名、' +
      '油猴记录回写、ffprobe 验收。用于「下这个账号的全部图/视频」「补上次没下完的媒体」。',
    whenToUse:
      '用户给出 x.com 账号主页（尤其 /all）并要求把媒体全部下到本地，或要求补齐/核对既有下载目录时。',
    content: readSkill(),
    invocation: { modelInvocable: true, userInvocable: true },
  })

  const tool = (definition) => ctx.tools.register({
    ...definition,
    output: {
      schema: { type: 'string' },
      render: (_args, value) => [{ type: 'text', text: value }],
    },
  })

  const run = async (argv, exec) => {
    const python = await resolvePython()
    return runCli(python, argv, { timeoutMs: settings.timeoutMs, signal: exec?.signal })
  }

  tool({
    name: 'x_media_plan',
    description:
      '枚举一个 X 账号的全部媒体并报缺口：先按 /all 游标翻页（含转推原帖），再补 /media ' +
      '本人媒体；输出帖数、媒体数、已在盘数、缺口数、体积估算与可用空间。不下载任何文件。',
    parameters: PLAN_SCHEMA,
    async execute(args, exec) {
      exec?.signal?.throwIfAborted?.()
      return run(planArgs(args, settings), exec)
    },
  })

  tool({
    name: 'x_media_download',
    description:
      '把 plan 找到的缺口串行下载到目标目录：.part 落盘后改名、文件间 2.5~6s、每 40 个歇 ' +
      '30~90s、429 按 reset 退避、空间低于阈值即暂停。可重复执行（已存在即跳过）。',
    parameters: DOWNLOAD_SCHEMA,
    async execute(args, exec) {
      exec?.signal?.throwIfAborted?.()
      return run(downloadArgs(args, settings), exec)
    },
  })

  tool({
    name: 'x_media_records',
    description:
      '按 `@作者_推文ID_序号.ext` 反推油猴记录表 xmd_records_v1（一条推文一条，多文件合并），' +
      'savedAt 取文件 mtime。产出的 JSON 供 x_media_inject 注入。',
    parameters: RECORDS_SCHEMA,
    async execute(args, exec) {
      exec?.signal?.throwIfAborted?.()
      return run(recordsArgs(args, settings), exec)
    },
  })

  tool({
    name: 'x_media_verify',
    description: '用 ffprobe / sips 抽查下载好的视频与图片，返回坏文件清单（空 = 全部可读）。',
    parameters: VERIFY_SCHEMA,
    async execute(args, exec) {
      exec?.signal?.throwIfAborted?.()
      return run(verifyArgs(args), exec)
    },
  })

  tool({
    name: 'x_media_inject',
    description:
      'macOS：把记录表分块写进已打开的 X 标签页 localStorage（xmd_records_v1），用 ' +
      'document.title 回读写入条数自检。注入后需刷新页面，按钮才会变绿 ✓。',
    parameters: INJECT_SCHEMA,
    async execute(args, exec) {
      exec?.signal?.throwIfAborted?.()
      return run(injectArgs(args), exec)
    },
  })

  // ---- 设置页：表单（两个必填参数）+ 后台任务 + 只读状态 ----
  // 走 connection.fetch（客户端用普通 fetch 打同名路径），不开新端口、不要额外权限。
  if (typeof ctx.inject === 'function') {
    ctx.inject(['connection'], scope => {
      const connection = scope.connection
      if (!connection || typeof connection.fetch?.register !== 'function') return

      const toolNames = [
        'x_media_plan', 'x_media_download', 'x_media_records',
        'x_media_verify', 'x_media_inject',
      ]
      const task = createTaskRunner({ settings, resolvePython })

      scope.effect(() => connection.fetch.register({
        path: STATUS_PATH,
        methods: ['GET'],
        requestBody: 'buffered',
        fetch: async () => {
          let python = null
          try {
            python = await resolvePython()
          } catch {
            python = null
          }
          const snapshot = task.snapshot()
          return jsonResponse(buildStatusPayload({
            stateDir: snapshot.stateDir || settings.stateDir,
            python,
            version: packageVersion(),
            tools: toolNames,
            skill: Boolean(settings.registerSkill),
            task: snapshot,
            form: task.form(),
          }))
        },
      }), 'x-media-download: status route')

      scope.effect(() => connection.fetch.register({
        path: RUN_PATH,
        methods: ['POST'],
        requestBody: 'buffered',
        fetch: async (request) => {
          let body = {}
          try {
            body = JSON.parse((await request.text()) || '{}')
          } catch {
            return jsonResponse({ error: '请求体不是合法 JSON' }, 400)
          }
          try {
            const started = task.start(body.url, body.dest, { dedupe: body.dedupe })
            return jsonResponse(started, 202)
          } catch (error) {
            return jsonResponse({ error: String(error?.message || error) }, 400)
          }
        },
      }), 'x-media-download: run route')

      scope.effect(() => connection.fetch.register({
        path: STOP_PATH,
        methods: ['POST'],
        requestBody: 'buffered',
        fetch: async () => jsonResponse(task.stop()),
      }), 'x-media-download: stop route')

      scope.effect(() => connection.fetch.register({
        path: INJECT_PATH,
        methods: ['POST'],
        requestBody: 'buffered',
        fetch: async (request) => {
          let body = {}
          try {
            body = JSON.parse((await request.text()) || '{}')
          } catch {
            return jsonResponse({ error: '请求体不是合法 JSON' }, 400)
          }
          try {
            return jsonResponse(await task.inject(body.handle))
          } catch (error) {
            return jsonResponse({ error: String(error?.message || error) }, 400)
          }
        },
      }), 'x-media-download: inject route')

      scope.effect(() => connection.fetch.register({
        path: REVEAL_PATH,
        methods: ['POST'],
        requestBody: 'buffered',
        fetch: async () => {
          const dir = expandHome(settings.stateDir)
          fs.mkdirSync(dir, { recursive: true })
          const opener = process.platform === 'darwin' ? 'open' : 'xdg-open'
          await new Promise((resolve, reject) => {
            execFile(opener, [dir], error => (error ? reject(error) : resolve()))
          })
          return jsonResponse({ ok: true, dir })
        },
      }), 'x-media-download: reveal route')
    })
  }
}
