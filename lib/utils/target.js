/**
 * 目标解析与表单校验：账号链接 → handle，两个必填参数 → 规范化的 {handle,url,dest}。
 * @module lib/utils/target
 */
import os from 'node:os'
import path from 'node:path'

import { expandHome } from './paths.js'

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
