/**
 * dsh-x-media-download — 装配层。
 *
 * 这个文件只做三件事：读配置、把「技能 / 工具 / 设置页路由」挂到宿主上、对外导出公共 API。
 * 具体实现按职责拆在 lib/ 下，方便单独测、单独改：
 *
 *   lib/config.js          默认配置
 *   lib/meta.js            包内路径（CLI / 技能文件）与版本
 *   lib/utils/paths.js     ~ 与相对路径展开
 *   lib/utils/json.js      原子读写 JSON、非空行数
 *   lib/utils/target.js    账号链接 → handle、两个必填参数的校验
 *   lib/cli/args.js        参数 → xma.py 命令行
 *   lib/cli/python.js      跑子进程、挑带 yt-dlp 的解释器
 *   lib/state/summary.js   状态目录摘要、status 响应
 *   lib/task/runner.js     plan → dedupe → download → records → inject 的任务编排
 *   lib/http/routes.js     设置页的 5 条路由
 *   lib/tools/*.js         5 个模型的工具（schema 与注册分开）
 *   lib/skill.js           运行时技能
 *
 * 约束（与 dsh-finish-line 一致，link 安装最稳）：不 import 任何 `@deepseek-ai/*`
 * 运行时包，只用 ctx 注入的宿主服务与 Node 内置模块。
 *
 * @module dsh-x-media-download
 */

import { DEFAULTS } from './lib/config.js'
import { createPythonResolver } from './lib/cli/python.js'
import { createTaskRunner } from './lib/task/runner.js'
import { registerRoutes } from './lib/http/routes.js'
import { registerSkill } from './lib/skill.js'
import { registerTools, TOOL_NAMES } from './lib/tools/register.js'

/** 插件 id，需与 cordis.patch.yml 的 id 一致。 */
export const name = 'x-media-download'

/** 依赖的宿主服务。 */
export const inject = ['tools', 'skills']

/**
 * 装配：技能 + 5 个工具 + 设置页路由。
 * @param {import('@deepseek-ai/cordis').Context} ctx
 * @param {Partial<typeof DEFAULTS>} config
 */
export function apply(ctx, config = {}) {
  const settings = { ...DEFAULTS, ...config }
  const resolvePython = createPythonResolver(settings)

  registerSkill(ctx, settings)
  registerTools(ctx, { settings, resolvePython })

  if (typeof ctx.inject === 'function') {
    ctx.inject(['connection'], scope => {
      const connection = scope.connection
      if (!connection || typeof connection.fetch?.register !== 'function') return
      const task = createTaskRunner({ settings, resolvePython })
      scope.effect(() => () => task.dispose(), 'x-media-download: task')
      registerRoutes(connection, {
        settings,
        task,
        resolvePython,
        toolNames: TOOL_NAMES,
        effect: scope.effect.bind(scope),
      })
    })
  }
}

// 公共 API 原样再导出：测试、文档与外部调用方仍然从包根取。
export { DEFAULTS } from './lib/config.js'
export { PLUGIN_DIR, CLI, SKILL_FILE, packageVersion } from './lib/meta.js'
export { expandHome } from './lib/utils/paths.js'
export { loadJson, saveJson, readJson, countLines } from './lib/utils/json.js'
export { parseHandle, validateRunInput } from './lib/utils/target.js'
export { planArgs, downloadArgs, recordsArgs, verifyArgs, injectArgs } from './lib/cli/args.js'
export { runCli, createPythonResolver } from './lib/cli/python.js'
export { summarizeState, buildStatusPayload } from './lib/state/summary.js'
export { createTaskRunner } from './lib/task/runner.js'
export {
  STATUS_PATH, RUN_PATH, STOP_PATH, INJECT_PATH, REVEAL_PATH, jsonResponse, registerRoutes,
} from './lib/http/routes.js'
export { TOOL_NAMES, registerTools } from './lib/tools/register.js'
export { SKILL_NAME, readSkill, registerSkill } from './lib/skill.js'
