/**
 * 设置页的数据面：只读状态、启动/停止任务、写入页面记录、打开状态目录。
 * 全部走 connection.fetch 注册（客户端用普通 fetch 打同名路径），不开新端口、不要额外权限。
 * @module lib/http/routes
 */
import fs from 'node:fs'
import { execFile } from 'node:child_process'

import { expandHome } from '../utils/paths.js'
import { packageVersion } from '../meta.js'
import { buildStatusPayload } from '../state/summary.js'

export const STATUS_PATH = '/api/x-media-download/status'
export const RUN_PATH = '/api/x-media-download/run'
export const STOP_PATH = '/api/x-media-download/stop'
export const INJECT_PATH = '/api/x-media-download/inject'
export const REVEAL_PATH = '/api/x-media-download/reveal'

/** 统一 JSON 响应。 */
export function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json; charset=utf-8' },
  })
}

/** 读请求体 JSON；非法 JSON 返回 null。 */
async function readBody(request) {
  try {
    return JSON.parse((await request.text()) || '{}')
  } catch {
    return null
  }
}

/**
 * 注册全部设置页路由。
 * @param {object} connection 宿主 connection 服务
 * @param {{settings: object, task: object, resolvePython: Function, toolNames: string[], effect: Function}} deps
 */
export function registerRoutes(connection, { settings, task, resolvePython, toolNames, effect }) {
  const route = (path, methods, fetch, label) => effect(() => connection.fetch.register({
    path, methods, requestBody: 'buffered', fetch,
  }), `x-media-download: ${label} route`)

  route(STATUS_PATH, ['GET'], async () => {
    let python = null
    try {
      python = await resolvePython()
    } catch {
      python = null
    }
    // 当时没开 X 标签页的话，这里每 30 秒悄悄补一次注入
    task.maybeReinject?.()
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
  }, 'status')

  route(RUN_PATH, ['POST'], async (request) => {
    const body = await readBody(request)
    if (!body) return jsonResponse({ error: '请求体不是合法 JSON' }, 400)
    try {
      return jsonResponse(task.start(body.url, body.dest, { dedupe: body.dedupe }), 202)
    } catch (error) {
      return jsonResponse({ error: String(error?.message || error) }, 400)
    }
  }, 'run')

  route(STOP_PATH, ['POST'], async () => jsonResponse(task.stop()), 'stop')

  route(INJECT_PATH, ['POST'], async (request) => {
    const body = await readBody(request)
    if (!body) return jsonResponse({ error: '请求体不是合法 JSON' }, 400)
    try {
      return jsonResponse(await task.inject(body.handle))
    } catch (error) {
      return jsonResponse({ error: String(error?.message || error) }, 400)
    }
  }, 'inject')

  route(REVEAL_PATH, ['POST'], async () => {
    const dir = expandHome(settings.stateDir)
    fs.mkdirSync(dir, { recursive: true })
    const opener = process.platform === 'darwin' ? 'open' : 'xdg-open'
    await new Promise((resolve, reject) => {
      execFile(opener, [dir], error => (error ? reject(error) : resolve()))
    })
    return jsonResponse({ ok: true, dir })
  }, 'reveal')
}
