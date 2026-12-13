/**
 * 把工具/表单参数翻译成 xma.py 的命令行参数。
 * 每个 builder 只做“形状转换”，不碰进程、不碰磁盘。
 * @module lib/cli/args
 */
import { DEFAULTS } from '../config.js'
import { expandHome } from '../utils/paths.js'
import { parseHandle } from '../utils/target.js'

/** 组 `xma.py plan` 的参数。 */
export function planArgs(args, config = DEFAULTS) {
  const out = ['plan', parseHandle(args.handle)]
  out.push('--state', expandHome(args.state || config.stateDir))
  out.push('--dest', expandHome(args.dest))
  for (const dir of args.scan || []) out.push('--scan', expandHome(dir))
  if (args.maxPages) out.push('--max-pages', String(args.maxPages))
  if (args.refresh) out.push('--refresh')
  return out
}

/** 组 `xma.py download` 的参数。 */
export function downloadArgs(args, config = DEFAULTS) {
  const out = ['download', '--state', expandHome(args.state || config.stateDir), '--dest', expandHome(args.dest)]
  if (args.skipIdsFile) out.push('--skip-ids', expandHome(args.skipIdsFile))
  if (args.minFreeGb != null) out.push('--min-free-gb', String(args.minFreeGb))
  if (args.dedupeContent ?? config.dedupeContent) out.push('--dedupe-content')
  return out
}

/** 组 `xma.py records` 的参数。 */
export function recordsArgs(args, config = DEFAULTS) {
  const state = expandHome(args.state || config.stateDir)
  const out = ['records', '--dest', expandHome(args.dest), '--state', state]
  out.push('--out', expandHome(args.out || `${state}/records.json`))
  return out
}

/** 组 `xma.py verify` 的参数。 */
export function verifyArgs(args) {
  const out = ['verify', '--dest', expandHome(args.dest)]
  if (args.sample) out.push('--sample', String(args.sample))
  return out
}

/** 组 `xma.py inject` 的参数。 */
export function injectArgs(args) {
  const out = ['inject', '--records', expandHome(args.records), '--url-contains', args.urlContains]
  if (args.chunk) out.push('--chunk', String(args.chunk))
  return out
}
