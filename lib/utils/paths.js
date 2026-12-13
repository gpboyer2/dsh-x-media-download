/**
 * 路径小工具：把 ~ 与相对路径统一成绝对路径。
 * @module lib/utils/paths
 */
import os from 'node:os'
import path from 'node:path'

/** 展开 ~ 与相对路径。 */
export function expandHome(input, cwd = process.cwd()) {
  if (!input) return input
  let out = String(input)
  if (out === '~') return os.homedir()
  if (out.startsWith('~/')) out = path.join(os.homedir(), out.slice(2))
  return path.isAbsolute(out) ? out : path.resolve(cwd, out)
}
