/**
 * 插件配置：一处声明默认值，index.js 与工具/路由都从这里取。
 * @module lib/config
 */
export const DEFAULTS = {
  /** Python 解释器；留空则自动挑一个能 import yt_dlp 的。 */
  python: '',
  /** 状态目录（游标、已枚举推文、失败清单）。 */
  stateDir: '~/.dsh/plugin-state/x-media-download',
  /** 单次 CLI 调用的超时；枚举一整条时间线可能跑十几分钟。 */
  timeoutMs: 3_600_000,
  /** 是否把作业规范注册成运行时技能（关掉后模型仍可用工具，但不再出现在技能列表）。 */
  registerSkill: true,
  /** 相同内容的图片只保留一份（同一张图被多条推文发过时）。 */
  dedupeContent: true,
}
