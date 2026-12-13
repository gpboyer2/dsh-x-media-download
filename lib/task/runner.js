/**
 * 设置页背后的任务：plan → dedupe → download → records → inject，串行、单实例、可停。
 * 状态只活在宿主进程里，进度来自子进程输出；持久化只写 ui.json（表单回填）。
 * @module lib/task/runner
 */
import fs from 'node:fs'
import path from 'node:path'
import { spawn } from 'node:child_process'

import { CLI, PLUGIN_DIR } from '../meta.js'
import { expandHome } from '../utils/paths.js'
import { loadJson, saveJson } from '../utils/json.js'
import { parseHandle } from '../utils/target.js'
import { validateRunInput } from '../utils/target.js'

export function createTaskRunner({ settings, resolvePython, spawnImpl = spawn }) {
  const dir = () => expandHome(settings.stateDir)
  const uiFile = () => path.join(dir(), 'ui.json')
  const state = {
    phase: 'idle', url: '', dest: '', handle: '', accountDir: '', dedupe: true,
    startedAt: null, finishedAt: null, exitCode: null, error: '',
    lines: [], child: null, stopped: false,
    result: null, injectPending: false, injected: 0, injectTries: 0, lastInjectAt: 0,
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

  /** 重启后还没有活动账号时，用上次表单里的账号定位状态目录。 */
  function accountPath() {
    if (state.accountDir) return state.accountDir
    try {
      const saved = loadJson(uiFile()) || {}
      const handle = saved.url ? parseHandle(saved.url) : ''
      return handle ? path.join(dir(), handle) : dir()
    } catch {
      return dir()
    }
  }

  /** 下载进度（download.json 由 CLI 每写一个文件就落盘一次）。 */
  function progress() {
    const file = path.join(accountPath(), 'download.json')
    const data = loadJson(file) || {}
    return {
      files: data.files || 0,
      bytes: data.bytes || 0,
      skipped: data.skipped || 0,
      failed: data.failed || 0,
      deduped: data.deduped || 0,
    }
  }

  /** 记录文件里的推文条数。 */
  function recordCount() {
    const file = path.join(accountPath(), 'records.json')
    const data = loadJson(file)
    return data ? Object.keys(data).length : 0
  }

  /** 注入步骤的输出里读回写条数。 */
  function lastInjectedCount() {
    for (let i = state.lines.length - 1; i >= 0; i -= 1) {
      const line = state.lines[i].trim()
      if (line.startsWith('{') && line.includes('"injected"')) {
        try {
          return Number(JSON.parse(line).injected) || 0
        } catch {
          return 0
        }
      }
    }
    return 0
  }

  function snapshot() {
    return {
      phase: state.phase,
      url: state.url,
      dest: state.dest,
      handle: state.handle,
      stateDir: accountPath(),
      startedAt: state.startedAt,
      finishedAt: state.finishedAt,
      exitCode: state.exitCode,
      error: state.error,
      running: Boolean(state.child),
      progress: progress(),
      result: state.result || loadJson(path.join(accountPath(), 'result.json')),
      injectPending: state.injectPending,
      injected: state.injected,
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
        // 页面上开着这个账号时，把 UserTweets 漏掉的帖子补齐（没开就跳过）
        ['harvest', ['harvest', '--dest', dest, '--state', accountDir,
          '--url-contains', `x.com/${state.handle}`, '--allow-missing'], { optional: true }],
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
        '--url-contains', `x.com/${state.handle}`, '--allow-missing']])
      for (const [phase, argv, options] of steps) {
        if (state.stopped) break
        const code = await runStep(phase, argv, python)
        if (state.stopped) break
        if (code !== 0 && options?.optional) {
          // 可选步骤（如 harvest）失败不阻断：下载照跑
          push(`${phase} 跳过（退出码 ${code}），继续`)
          continue
        }
        if (code !== 0) {
          state.phase = 'error'
          state.error = `${phase} 失败（退出码 ${code}），看下面的日志`
          state.finishedAt = Date.now()
          return
        }
      }
      state.injected = lastInjectedCount()
      state.injectPending = state.injected === 0
      state.lastInjectAt = Date.now()
      if (state.stopped) {
        state.phase = 'stopped'
      } else {
        state.phase = 'done'
      }
      state.finishedAt = Date.now()
      state.result = {
        ...progress(),
        records: recordCount(),
        injected: state.injected,
        injectPending: state.injectPending,
        finishedAt: state.finishedAt,
      }
      saveJson(path.join(state.accountDir, 'result.json'), state.result)
      if (state.injectPending) startInjectWatch()
    } catch (error) {
      state.phase = 'error'
      state.error = String(error?.message || error)
      state.finishedAt = Date.now()
    }
  }

  /** 记录还没写进页面时，宿主自己每 60 秒试一次（最多 2 小时），不依赖设置页开着。 */
  function startInjectWatch() {
    if (state.watch) return
    state.watch = setInterval(() => {
      if (!state.injectPending || state.child) return
      if (state.injectTries >= 120) {
        clearInterval(state.watch)
        state.watch = null
        return
      }
      state.injectTries += 1
      state.lastInjectAt = Date.now()
      Promise.resolve(api.inject(state.handle)).catch(() => {})
    }, 60_000)
    state.watch.unref?.()
  }

  function stopInjectWatch() {
    if (!state.watch) return
    clearInterval(state.watch)
    state.watch = null
  }

  const api = {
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
      state.result = null
      state.injectPending = false
      state.injected = 0
      state.injectTries = 0
      state.lastInjectAt = 0
      fs.mkdirSync(dir(), { recursive: true })
      fs.mkdirSync(state.accountDir, { recursive: true })
      saveJson(uiFile(), { url: input.url, dest: input.dest, dedupe: state.dedupe })
      run(input.url, input.dest)
      return { started: true, handle: input.handle, dest: input.dest, dedupe: state.dedupe }
    },
    /**
     * 记录没写进页面时（当时没开 X 标签页），后台每 30 秒悄悄重试一次。
     * 用户之后打开该账号主页，就会自动补上 ✓，不用再点任何按钮。
     */
    async maybeReinject() {
      if (!state.injectPending || state.child) return
      if (Date.now() - state.lastInjectAt < 30_000) return
      if (state.injectTries >= 40) return
      state.injectTries += 1
      state.lastInjectAt = Date.now()
      try {
        await this.inject(state.handle)
      } catch {
        /* 没有标签页是常态，下次轮询再试 */
      }
    },
    async inject(handle) {
      const target = String(handle || state.handle || '').trim()
      if (!/^[A-Za-z0-9_]{1,15}$/.test(target)) throw new Error('先跑一次，或指定账号')
      const python = await resolvePython()
      const records = path.join(dir(), target, 'records.json')
      if (!fs.existsSync(records)) throw new Error(`没有找到 ${target} 的记录文件，先跑一次下载`)
      const code = await runStep('inject', ['inject', '--records', records,
        '--url-contains', `x.com/${target}`, '--allow-missing'], python)
      const tail = state.lines.slice(-3).join(' ')
      if (code !== 0) throw new Error(`写入失败（退出码 ${code}）：${tail}`)
      state.injected = lastInjectedCount()
      state.injectPending = state.injected === 0
      if (!state.injectPending) stopInjectWatch()
      if (state.result) state.result = { ...state.result, injected: state.injected, injectPending: state.injectPending }
      return { ok: true, handle: target, records, injected: state.injected, detail: tail }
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
    dispose() {
      stopInjectWatch()
      try {
        state.child?.kill('SIGTERM')
      } catch {
        /* 进程可能已经退出 */
      }
    },
  }

  return api
}
