/**
 * 流水线的步骤表：顺序即依赖，harvest 是可选的补齐步骤。
 * @module lib/task/steps
 */
import path from 'node:path'

/**
 * @param {{handle: string, dest: string, accountDir: string, dedupe: boolean}} plan
 * @returns {Array<[string, string[], {optional?: boolean}?]>} [阶段名, argv, 选项]
 */
export function buildSteps({ handle, dest, accountDir, dedupe }) {
  const steps = [
    ['plan', ['plan', handle, '--dest', dest, '--state', accountDir]],
    // 页面上开着这个账号时，把 UserTweets 漏掉的帖子补齐（没开就跳过）
    ['harvest', ['harvest', '--dest', dest, '--state', accountDir,
      '--url-contains', `x.com/${handle}`, '--allow-missing'], { optional: true }],
  ]
  if (dedupe) {
    // 先合并目录里已有的相同图片，再下载，避免边下边判重
    steps.push(['dedupe', ['dedupe', '--dest', dest, '--state', accountDir, '--apply']])
  }
  steps.push(['download', ['download', '--dest', dest, '--state', accountDir]
    .concat(dedupe ? ['--dedupe-content'] : [])])
  steps.push(['records', ['records', '--dest', dest, '--state', accountDir,
    '--out', path.join(accountDir, 'records.json')]])
  // 最后一步把记录写进已打开的 X 标签页；没开标签页就跳过，不算失败
  steps.push(['inject', ['inject', '--records', `${accountDir}/records.json`,
    '--url-contains', `x.com/${handle}`, '--allow-missing']])
  return steps
}
