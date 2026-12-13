/**
 * JSON 与行数读写：原子落盘（先写 .tmp 再 rename），读不到就给默认值。
 * @module lib/utils/json
 */
import fs from 'node:fs'
import path from 'node:path'

/** 读 JSON；文件缺失或损坏返回 default。 */
export function readJson(file) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'))
  } catch {
    return null
  }
}

/** readJson 的别名，保留调用点语义（“加载状态”）。 */
export function loadJson(file, fallback = null) {
  const value = readJson(file)
  return value === null ? fallback : value
}

/** 原子写 JSON：先写 .tmp，再 rename，避免半截文件。 */
export function saveJson(file, value) {
  fs.mkdirSync(path.dirname(file), { recursive: true })
  const tmp = file + '.tmp'
  fs.writeFileSync(tmp, JSON.stringify(value, null, 2), 'utf8')
  fs.renameSync(tmp, file)
}

/** 非空行数；文件不存在算 0。 */
export function countLines(file) {
  try {
    return fs.readFileSync(file, 'utf8').split('\n').filter(line => line.trim()).length
  } catch {
    return 0
  }
}
