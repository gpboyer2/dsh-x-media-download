/**
 * 五个工具的参数 schema（宿主 registry 直接接受的 JSON Schema 形态）。
 * 单独成文件，方便注册逻辑与 schema 各自演进。
 * @module lib/tools/schemas
 */
export const PLAN_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    handle: { type: 'string', required: true, description: '账号 handle、@handle 或 https://x.com/<handle>/all' },
    dest: { type: 'string', required: true, description: '下载目标目录（外置盘请写绝对路径）' },
    state: { type: 'string', description: '状态目录，默认 ~/.dsh/plugin-state/x-media-download' },
    scan: { type: 'array', items: { type: 'string' }, description: '额外视为“已下载”的目录，可多个' },
    maxPages: { type: 'integer', description: '最多翻几页，0 = 翻到底' },
    refresh: { type: 'boolean', description: '已翻到底后仍从最新重翻一遍' },
  },
}

export const DOWNLOAD_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    dest: { type: 'string', required: true, description: '下载目标目录' },
    state: { type: 'string', description: '状态目录' },
    skipIdsFile: { type: 'string', description: '已下载推文 id 清单（一行一个），这些整条跳过' },
    minFreeGb: { type: 'number', description: '可用空间低于此值就暂停，默认 15' },
    dedupeContent: { type: 'boolean', description: '相同内容的图片只保留一份' },
  },
}

export const RECORDS_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    dest: { type: 'string', required: true, description: '要反推记录的目录' },
    out: { type: 'string', description: '记录 JSON 落盘路径' },
  },
}

export const VERIFY_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    dest: { type: 'string', required: true, description: '要抽查的目录' },
    sample: { type: 'integer', description: '视频/图片各抽几个，默认 8' },
  },
}

export const INJECT_SCHEMA = {
  type: 'object',
  additionalProperties: false,
  properties: {
    records: { type: 'string', required: true, description: 'records 子命令产出的 JSON' },
    urlContains: { type: 'string', required: true, description: '目标标签页 URL 里的一段，如账号名' },
    chunk: { type: 'integer', description: '每批注入多少条，默认 70' },
  },
}
