/**
 * 包内路径与版本：插件根目录、CLI 入口、技能文件。
 * @module lib/meta
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

/** 插件根目录（lib/ 的上一级）。 */
export const PLUGIN_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')

/** 随包分发的 CLI 入口。 */
export const CLI = path.join(PLUGIN_DIR, 'scripts', 'xma.py')

/** 作业规范正文（运行时技能的 content）。 */
export const SKILL_FILE = path.join(PLUGIN_DIR, 'skill', 'SKILL.md')

/** 包版本，给设置页显示；读不到就是 null，不抛错。 */
export function packageVersion() {
  try {
    return JSON.parse(fs.readFileSync(path.join(PLUGIN_DIR, 'package.json'), 'utf8')).version || null
  } catch {
    return null
  }
}
