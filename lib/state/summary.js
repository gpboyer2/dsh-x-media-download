/**
 * 状态目录的只读摘要：设置页用它渲染「上次枚举到哪、还剩多少失败」。
 * @module lib/state/summary
 */
import fs from 'node:fs'
import path from 'node:path'

import { expandHome } from '../utils/paths.js'
import { countLines, readJson } from '../utils/json.js'

/** 读状态目录，缺文件就给 null，不抛错。 */
export function summarizeState(stateDir) {
  const dir = expandHome(stateDir)
  const state = readJson(path.join(dir, 'state.json')) || {}
  const records = readJson(path.join(dir, 'records.json'))
  const download = readJson(path.join(dir, 'download.json')) || {}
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
    // 本次失败看 download.json（每轮清零），历史失败另算，别把历史当成本轮
    failures: download.failed || 0,
    failuresHistory: countLines(path.join(dir, 'failures.jsonl')),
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
