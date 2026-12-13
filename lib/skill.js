/**
 * 运行时技能：把作业规范（skill/SKILL.md）挂进技能目录。
 * @module lib/skill
 */
import fs from 'node:fs'

import { SKILL_FILE } from './meta.js'

/** 技能名（与设置页、文档保持一致）。 */
export const SKILL_NAME = 'x-media-download'

/** 读技能正文；文件缺失就是安装损坏，不静默兜底。 */
export function readSkill() {
  return fs.readFileSync(SKILL_FILE, 'utf8')
}

/** 注册技能（settings.registerSkill 为 false 时跳过）。 */
export function registerSkill(ctx, settings) {
  if (!settings.registerSkill) return
  ctx.skills.register({
    name: SKILL_NAME,
    description:
      '把 X 账号的全部媒体（含转推原帖）枚举并下载到本地：/all 游标翻页、原推命名、' +
      '油猴记录回写、ffprobe 验收。用于「下这个账号的全部图/视频」「补上次没下完的媒体」。',
    whenToUse:
      '用户给出 x.com 账号主页（尤其 /all）并要求把媒体全部下到本地，或要求补齐/核对既有下载目录时。',
    content: readSkill(),
    invocation: { modelInvocable: true, userInvocable: true },
  })
}
