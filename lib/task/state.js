/**
 * 任务状态的纯函数：初始值、日志缓冲、进度读取、快照组装。
 * 不碰进程、不碰 spawn，方便单测。
 * @module lib/task/state
 */
import path from 'node:path'

import { loadJson } from '../utils/json.js'
import { parseHandle } from '../utils/target.js'

/** 一次运行的内存状态。 */
export function createState() {
  return {
    phase: 'idle', url: '', dest: '', handle: '', accountDir: '', dedupe: true,
    startedAt: null, finishedAt: null, exitCode: null, error: '',
    lines: [], child: null, stopped: false,
    result: null, injectPending: false, injected: 0, injectTries: 0, lastInjectAt: 0,
  }
}

/** 追加一行日志，只留最近 400 行。 */
export function pushLine(state, line) {
  if (!line) return
  state.lines.push(line)
  if (state.lines.length > 400) state.lines.splice(0, state.lines.length - 400)
}

/** 重启后还没有活动账号时，用上次表单里的账号定位状态目录。 */
export function accountPath(state, baseDir) {
  if (state.accountDir) return state.accountDir
  try {
    const saved = loadJson(path.join(baseDir, 'ui.json')) || {}
    const handle = saved.url ? parseHandle(saved.url) : ''
    return handle ? path.join(baseDir, handle) : baseDir
  } catch {
    return baseDir
  }
}

/** 下载进度（download.json 由 CLI 每写一个文件就落盘一次）。 */
export function readProgress(dirPath) {
  const data = loadJson(path.join(dirPath, 'download.json')) || {}
  return {
    files: data.files || 0,
    bytes: data.bytes || 0,
    skipped: data.skipped || 0,
    failed: data.failed || 0,
    deduped: data.deduped || 0,
  }
}

/** 记录文件里的推文条数。 */
export function readRecordCount(dirPath) {
  const data = loadJson(path.join(dirPath, 'records.json'))
  return data ? Object.keys(data).length : 0
}

/** 注入步骤的输出里读回写条数。 */
export function lastInjectedCount(lines) {
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    const line = lines[i].trim()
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

/** 给 HTTP 层的快照：内存状态 + 磁盘上的进度/结论。 */
export function buildSnapshot(state, baseDir) {
  const dirPath = accountPath(state, baseDir)
  return {
    phase: state.phase,
    url: state.url,
    dest: state.dest,
    handle: state.handle,
    stateDir: dirPath,
    startedAt: state.startedAt,
    finishedAt: state.finishedAt,
    exitCode: state.exitCode,
    error: state.error,
    running: Boolean(state.child),
    progress: readProgress(dirPath),
    result: state.result || loadJson(path.join(dirPath, 'result.json')),
    injectPending: state.injectPending,
    injected: state.injected,
    log: state.lines.slice(-40),
  }
}
