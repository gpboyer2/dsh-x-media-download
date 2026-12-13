#!/usr/bin/env node
/**
 * 把 src/client/*.js 拼成浏览器可加载的 client.js。
 *
 * 客户端 bundle 必须是单文件（宿主用 window.__ModuleLoader__.load 注入），
 * 所以源码按职责拆开、构建时按固定顺序拼接。顺序即依赖顺序：
 *   config → format → styles → api → components → bootstrap
 *
 * 用法：
 *   node scripts/build-client.mjs           # 重新生成 client.js
 *   node scripts/build-client.mjs --check   # 只校验 client.js 是否与源码同步（CI 用）
 */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const SRC = path.join(ROOT, 'src', 'client')
const OUT = path.join(ROOT, 'client.js')

/** 拼接顺序即依赖顺序，别随手改。 */
export const ORDER = ['config.js', 'format.js', 'styles.js', 'api.js', 'components.js', 'bootstrap.js']

const HEADER = `// dsh-x-media-download — client half.
// 由 scripts/build-client.mjs 从 src/client/*.js 生成；改逻辑请改源码再重新构建。
(function () {
  'use strict';

`

const FOOTER = `
})();
`

/** 生成 client.js 的完整内容。 */
export function build() {
  const parts = ORDER.map(name => {
    const file = path.join(SRC, name)
    const body = fs.readFileSync(file, 'utf8').replace(/\s+$/, '')
    return `  // ---- ${name} ----\n${body}\n`
  })
  return HEADER + parts.join('\n') + FOOTER
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const next = build()
  if (process.argv.includes('--check')) {
    const current = fs.existsSync(OUT) ? fs.readFileSync(OUT, 'utf8') : ''
    if (current !== next) {
      console.error('client.js 与 src/client/*.js 不同步：跑 `node scripts/build-client.mjs` 重新生成')
      process.exit(1)
    }
    console.log('client.js 与源码同步')
  } else {
    fs.writeFileSync(OUT, next)
    console.log(`wrote ${path.relative(ROOT, OUT)} (${next.length} bytes)`)
  }
}
