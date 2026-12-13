/**
 * 注册五个面向模型的工具。每个工具只做「参数 → CLI argv → 文本结果」，
 * 真正的活儿在随包的 scripts/xma.py 里，便于单独跑和单独测。
 * @module lib/tools/register
 */
import { downloadArgs, injectArgs, planArgs, recordsArgs, verifyArgs } from '../cli/args.js'
import { runCli } from '../cli/python.js'
import { DOWNLOAD_SCHEMA, INJECT_SCHEMA, PLAN_SCHEMA, RECORDS_SCHEMA, VERIFY_SCHEMA } from './schemas.js'

/** 工具名，设置页与状态响应共用一份。 */
export const TOOL_NAMES = [
  'x_media_plan', 'x_media_download', 'x_media_records', 'x_media_verify', 'x_media_inject',
]

/**
 * @param {object} ctx cordis 上下文（需要 ctx.tools）
 * @param {{settings: object, resolvePython: Function}} deps
 */
export function registerTools(ctx, { settings, resolvePython }) {
  const tool = (definition) => ctx.tools.register({
    ...definition,
    output: {
      schema: { type: 'string' },
      render: (_args, value) => [{ type: 'text', text: value }],
    },
  })

  const run = async (argv, exec) => {
    const python = await resolvePython()
    return runCli(python, argv, { timeoutMs: settings.timeoutMs, signal: exec?.signal })
  }

  tool({
    name: 'x_media_plan',
    description:
      '枚举一个 X 账号的全部媒体并报缺口：先按 /all 游标翻页（含转推原帖），再补 /media ' +
      '本人媒体；输出帖数、媒体数、已在盘数、缺口数、体积估算与可用空间。不下载任何文件。',
    parameters: PLAN_SCHEMA,
    async execute(args, exec) {
      exec?.signal?.throwIfAborted?.()
      return run(planArgs(args, settings), exec)
    },
  })

  tool({
    name: 'x_media_download',
    description:
      '把 plan 找到的缺口串行下载到目标目录：.part 落盘后改名、文件间 2.5~6s、每 40 个歇 ' +
      '30~90s、429 按 reset 退避、空间低于阈值即暂停。可重复执行（已存在即跳过）。',
    parameters: DOWNLOAD_SCHEMA,
    async execute(args, exec) {
      exec?.signal?.throwIfAborted?.()
      return run(downloadArgs(args, settings), exec)
    },
  })

  tool({
    name: 'x_media_records',
    description:
      '按 `@作者_推文ID_序号.ext` 反推油猴记录表 xmd_records_v1（一条推文一条，多文件合并），' +
      'savedAt 取文件 mtime。产出的 JSON 供 x_media_inject 注入。',
    parameters: RECORDS_SCHEMA,
    async execute(args, exec) {
      exec?.signal?.throwIfAborted?.()
      return run(recordsArgs(args, settings), exec)
    },
  })

  tool({
    name: 'x_media_verify',
    description: '用 ffprobe / sips 抽查下载好的视频与图片，返回坏文件清单（空 = 全部可读）。',
    parameters: VERIFY_SCHEMA,
    async execute(args, exec) {
      exec?.signal?.throwIfAborted?.()
      return run(verifyArgs(args), exec)
    },
  })

  tool({
    name: 'x_media_inject',
    description:
      'macOS：把记录表分块写进已打开的 X 标签页 localStorage（xmd_records_v1），用 ' +
      'document.title 回读写入条数自检。注入后需刷新页面，按钮才会变绿 ✓。',
    parameters: INJECT_SCHEMA,
    async execute(args, exec) {
      exec?.signal?.throwIfAborted?.()
      return run(injectArgs(args), exec)
    },
  })
}
