/**
 * 子进程执行：跑 xma.py，并挑一个能 import yt_dlp 的解释器。
 * @module lib/cli/python
 */
import { execFile } from 'node:child_process'

import { DEFAULTS } from '../config.js'
import { CLI, PLUGIN_DIR } from '../meta.js'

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
