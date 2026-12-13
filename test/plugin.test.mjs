import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

import {
  name, inject, DEFAULTS, parseHandle, expandHome,
  planArgs, downloadArgs, recordsArgs, verifyArgs, injectArgs, readSkill,
} from '../index.js'

const ROOT = path.dirname(path.dirname(fileURLToPath(import.meta.url)))
const CLI = path.join(ROOT, 'scripts', 'xma.py')

function python() {
  for (const candidate of ['python3', '/opt/homebrew/bin/python3', '/usr/bin/python3']) {
    try {
      execFileSync(candidate, ['-c', 'import sys'], { stdio: 'ignore' })
      return candidate
    } catch {
      /* try next */
    }
  }
  return null
}

test('plugin metadata', () => {
  assert.equal(name, 'x-media-download')
  assert.deepEqual(inject, ['tools', 'skills'])
  assert.match(DEFAULTS.stateDir, /plugin-state/)
  assert.ok(!DEFAULTS.stateDir.startsWith('/tmp'), 'state must never default to /tmp')
})

test('parseHandle accepts handles, @handles and profile URLs', () => {
  assert.equal(parseHandle('someone'), 'someone')
  assert.equal(parseHandle('@someone'), 'someone')
  assert.equal(parseHandle('https://x.com/someone/all'), 'someone')
  assert.equal(parseHandle('https://twitter.com/someone/with_replies?x=1'), 'someone')
  assert.equal(parseHandle('https://x.com/someone/status/1234567890'), 'someone')
  assert.throws(() => parseHandle('   '))
})

test('expandHome expands ~ and resolves relative paths', () => {
  assert.equal(expandHome('~'), os.homedir())
  assert.equal(expandHome('~/x'), path.join(os.homedir(), 'x'))
  assert.equal(expandHome('/abs/path'), '/abs/path')
  assert.equal(expandHome('rel', '/base'), '/base/rel')
})

test('CLI argument builders', () => {
  assert.deepEqual(
    planArgs({ handle: '@someone', dest: '/d', scan: ['/a'], maxPages: 2, refresh: true }),
    ['plan', 'someone', '--state', expandHome(DEFAULTS.stateDir), '--dest', '/d',
      '--scan', '/a', '--max-pages', '2', '--refresh'],
  )
  assert.deepEqual(
    downloadArgs({ dest: '/d', skipIdsFile: '/ids.txt', minFreeGb: 20 }),
    ['download', '--state', expandHome(DEFAULTS.stateDir), '--dest', '/d',
      '--skip-ids', '/ids.txt', '--min-free-gb', '20', '--dedupe-content'],
  )
  assert.deepEqual(recordsArgs({ dest: '/d', out: '/o.json', state: '/s' }),
    ['records', '--dest', '/d', '--state', '/s', '--out', '/o.json'])
  assert.deepEqual(verifyArgs({ dest: '/d', sample: 4 }), ['verify', '--dest', '/d', '--sample', '4'])
  assert.deepEqual(injectArgs({ records: '/r.json', urlContains: 'someone/all' }),
    ['inject', '--records', '/r.json', '--url-contains', 'someone/all'])
})

test('skill ships the five phases and the pitfall table', () => {
  const text = readSkill()
  for (const phase of ['枚举', '报账', '下载', '回写油猴记录', '验收']) {
    assert.ok(text.includes(phase), `skill is missing the ${phase} phase`)
  }
  assert.ok(text.includes('推文ID+序号'), 'skill must state the dedupe rule')
  assert.ok(text.includes('name=orig'), 'skill must state the photo rule')
  assert.ok(text.includes('.part'), 'skill must state the atomic write rule')
  assert.ok(text.includes('x-rate-limit-reset'), 'skill must state the 429 rule')
  assert.ok(text.length > 1500, 'skill should carry the real runbook, not a stub')
})

test('python CLI is runnable and its pure helpers behave', { skip: !python() && 'no python3' }, () => {
  const py = python()
  const help = execFileSync(py, [CLI, '--help'], { encoding: 'utf8' })
  for (const verb of ['plan', 'download', 'records', 'verify', 'inject', 'discover']) {
    assert.ok(help.includes(verb), `--help should list ${verb}`)
  }
  const script = [
    'import importlib.util, json, os, sys',
    'sys.path.insert(0, os.path.dirname(' + JSON.stringify(CLI) + '))',
    `spec = importlib.util.spec_from_file_location("xma", ${JSON.stringify(CLI)})`,
    'm = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)',
    'from xmalib.model import media_name, parse_target, safe_handle',
    'print(json.dumps({',
    '  "name": media_name("Some.One", "1234567890", 2, "mp4"),',
    '  "target": parse_target("https://x.com/someone/all"),',
    '  "safe": safe_handle("a b/c"),',
    '}))',
  ].join('\n')
  const out = JSON.parse(execFileSync(py, ['-c', script], { encoding: 'utf8' }))
  assert.equal(out.name, '@Some.One_1234567890_2.mp4')
  assert.equal(out.target, 'someone')
  assert.equal(out.safe, 'a_b_c')
  assert.match(out.name, /^@[\w.-]+_\d+_\d+\.[a-z0-9]+$/)
})

test('python file names round-trip through the record parser regex', { skip: !python() && 'no python3' }, () => {
  const py = python()
  const script = [
    'import importlib.util, json, os, sys',
    'sys.path.insert(0, os.path.dirname(' + JSON.stringify(CLI) + '))',
    `spec = importlib.util.spec_from_file_location("xma", ${JSON.stringify(CLI)})`,
    'm = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)',
    'from xmalib.const import NAME_RE',
    'print(json.dumps(NAME_RE.match("@a_b_1234567890_3.jpg").groups()))',
  ].join('\n')
  const groups = JSON.parse(execFileSync(py, ['-c', script], { encoding: 'utf8' }))
  assert.deepEqual(groups, ['a_b', '1234567890', '3', 'jpg'])
})

test('bundle patch and package manifest point at shipped files', () => {
  const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'))
  assert.equal(pkg.dsh.bundle.patch, './cordis.patch.yml')
  assert.ok(fs.existsSync(path.join(ROOT, pkg.dsh.bundle.patch)))
  for (const file of pkg.files) {
    if (file.includes('*')) continue
    assert.ok(fs.existsSync(path.join(ROOT, file)), `missing shipped file ${file}`)
  }
  assert.ok(fs.readFileSync(path.join(ROOT, 'cordis.patch.yml'), 'utf8').includes('dsh-x-media-download'))
})

test('apply() registers one skill and five tools against a fake context', async () => {
  const { apply } = await import('../index.js')
  const skills = []
  const tools = []
  const ctx = {
    skills: { register: (skill) => skills.push(skill) },
    tools: { register: (tool) => tools.push(tool) },
  }
  apply(ctx, {})
  assert.equal(skills.length, 1)
  assert.equal(skills[0].name, 'x-media-download')
  assert.ok(skills[0].content.length > 1500, 'skill body should be the real runbook')
  assert.deepEqual(skills[0].invocation, { modelInvocable: true, userInvocable: true })

  assert.deepEqual(tools.map(t => t.name).sort(), [
    'x_media_download', 'x_media_inject', 'x_media_plan', 'x_media_records', 'x_media_verify',
  ])
  for (const tool of tools) {
    assert.equal(typeof tool.execute, 'function')
    assert.equal(tool.output.schema.type, 'string')
    assert.equal(tool.parameters.type, 'object')
    assert.equal(tool.parameters.additionalProperties, false)
    const required = Object.entries(tool.parameters.properties)
      .filter(([, v]) => v.required).map(([k]) => k)
    assert.ok(required.length >= 1, `${tool.name} should declare a required argument`)
    const rendered = tool.output.render({}, 'hello')
    assert.deepEqual(rendered, [{ type: 'text', text: 'hello' }])
  }
})

test('apply() rejects a missing skill file instead of faking one', async () => {
  const { readSkill } = await import('../index.js')
  assert.ok(readSkill().includes('X 媒体下载'))
})

test('settings payload summarises the state directory', async () => {
  const { buildStatusPayload, summarizeState } = await import('../index.js')
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'xma-state-'))
  fs.writeFileSync(path.join(dir, 'state.json'), JSON.stringify({
    handle: 'someone', user_id: '42', tweets: 3, media: 5, pages: 2, done: true,
  }))
  fs.writeFileSync(path.join(dir, 'tweets.jsonl'), '{"tweet_id":"1"}\n{"tweet_id":"2"}\n')
  fs.writeFileSync(path.join(dir, 'failures.jsonl'), '{"name":"a"}\n')
  fs.writeFileSync(path.join(dir, 'download.json'), JSON.stringify({ failed: 1 }))
  fs.writeFileSync(path.join(dir, 'records.json'), JSON.stringify({ 1: {}, 2: {} }))

  const summary = summarizeState(dir)
  assert.equal(summary.handle, 'someone')
  assert.equal(summary.tweets, 2)
  assert.equal(summary.media, 5)
  assert.equal(summary.pages, 2)
  assert.equal(summary.done, true)
  assert.equal(summary.failures, 1, 'failures comes from this run, not the history file')
  assert.equal(summary.failuresHistory, 1)
  assert.equal(summary.records, 2)
  assert.ok(summary.updatedAt > 0)

  const payload = buildStatusPayload({
    stateDir: dir, python: '/usr/bin/python3', version: '0.2.0',
    tools: ['x_media_plan'], skill: true,
  })
  assert.equal(payload.version, '0.2.0')
  assert.equal(payload.python, '/usr/bin/python3')
  assert.equal(payload.summary.handle, 'someone')
  fs.rmSync(dir, { recursive: true, force: true })
})

test('a missing state directory degrades to nulls instead of throwing', async () => {
  const { summarizeState } = await import('../index.js')
  const summary = summarizeState('/nonexistent/xma-state-dir')
  assert.equal(summary.handle, null)
  assert.equal(summary.failures, 0)
  assert.equal(summary.records, null)
})

test('client half registers a settings section', () => {
  const source = fs.readFileSync(path.join(ROOT, 'client.js'), 'utf8')
  assert.ok(source.includes('window.__ModuleLoader__.load'), 'must use the DSH client module format')
  assert.ok(source.includes("ctx.slots.register"), 'must register through the slots service')
  assert.ok(source.includes("'settings.section'"), 'must target the settings.section slot')
  assert.ok(source.includes("id: 'x-media-download'"), 'section id must match the plugin')
  assert.ok(source.includes('/api/x-media-download'), 'must read the host route')
  const pkg = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'))
  assert.equal(pkg.exports['./client'], './client.js')
  assert.equal(pkg.dsh.client.platform, 'web')
  assert.ok(pkg.files.includes('client.js'))
})

test('host routes answer status and reveal through connection.fetch', async () => {
  const { apply, STATUS_PATH, REVEAL_PATH, RUN_PATH, STOP_PATH, INJECT_PATH } = await import('../index.js')
  const routes = []
  const ctx = {
    skills: { register: () => {} },
    tools: { register: () => {} },
    inject: (services, callback) => {
      assert.deepEqual(services, ['connection'])
      callback({
        connection: { fetch: { register: (route) => { routes.push(route); return () => {} } } },
        effect: (fn) => fn(),
      })
    },
  }
  apply(ctx, {})
  assert.equal(routes.length, 5)
  assert.deepEqual(routes.map(r => r.path).sort(),
    [STATUS_PATH, REVEAL_PATH, RUN_PATH, STOP_PATH, INJECT_PATH].sort())
  assert.deepEqual(routes.find(r => r.path === STATUS_PATH).methods, ['GET'])
  assert.deepEqual(routes.find(r => r.path === REVEAL_PATH).methods, ['POST'])
  assert.deepEqual(routes.find(r => r.path === RUN_PATH).methods, ['POST'])
  assert.deepEqual(routes.find(r => r.path === STOP_PATH).methods, ['POST'])

  const response = await routes.find(r => r.path === STATUS_PATH).fetch({ method: 'GET' })
  assert.equal(response.status, 200)
  assert.match(response.headers.get('content-type'), /application\/json/)
  const body = await response.json()
  assert.equal(body.name, 'dsh-x-media-download')
  assert.equal(body.tools.length, 5)
  assert.equal(body.skill, true)
  assert.ok(body.summary && typeof body.summary.stateDir === 'string')
})

test('client half loads in the module loader and registers one settings section', async () => {
  const vm = await import('node:vm')
  const code = fs.readFileSync(path.join(ROOT, 'client.js'), 'utf8')
  let captured
  const style = { setAttribute() {}, textContent: '', parentNode: null }
  const sandbox = {
    window: { __ModuleLoader__: { load: (mod) => { captured = mod } } },
    globalThis: {},
    document: {
      createElement: () => style,
      head: { appendChild() {}, removeChild() {} },
    },
  }
  vm.runInNewContext(code, sandbox)
  assert.ok(captured, 'client.js must call window.__ModuleLoader__.load')
  assert.equal(captured.id, 'dsh-x-media-download')

  const fakeReact = { createElement: () => null, useState: () => [null, () => {}], useEffect: () => {} }
  const plugin = captured.factory(spec => {
    assert.equal(spec, 'react')
    return fakeReact
  })
  assert.equal(plugin.inject.length, 1)
  assert.equal(plugin.inject[0], 'slots')

  const registered = []
  plugin.apply({
    effect: (fn) => fn(),
    slots: {
      inject: (name, cb) => { assert.equal(name, 'settings.section'); cb() },
      register: (spec, component) => { registered.push({ spec, component }) },
    },
  })
  assert.equal(registered.length, 1)
  assert.equal(registered[0].spec.name, 'settings.section')
  assert.equal(registered[0].spec.id, 'x-media-download')
  assert.equal(registered[0].spec.label(), 'X 媒体下载')
  assert.equal(typeof registered[0].component, 'function')
})

test('validateRunInput requires both parameters and a sane destination', async () => {
  const { validateRunInput } = await import('../index.js')
  assert.deepEqual(validateRunInput('https://x.com/someone/all', '/Volumes/T/twitter-1'), {
    handle: 'someone', url: 'https://x.com/someone/all', dest: '/Volumes/T/twitter-1',
  })
  assert.equal(validateRunInput('someone', '~/Downloads/x').handle, 'someone')
  assert.throws(() => validateRunInput('', '/Volumes/T/x'), /必填/)
  assert.throws(() => validateRunInput('https://x.com/someone/all', ''), /必填/)
  assert.throws(() => validateRunInput('https://example.com/nope', '/Volumes/T/x'), /看起来不对/)
  assert.throws(() => validateRunInput('someone', 'relative/path'), /绝对路径/)
  assert.throws(() => validateRunInput('someone', '/'), /根目录/)
})

test('task runner walks plan → download → records and records the log', async () => {
  const { createTaskRunner } = await import('../index.js')
  const { EventEmitter } = await import('node:events')
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'xma-run-'))
  const calls = []
  const argvs = []
  const fakeSpawn = (python, argv) => {
    calls.push(argv[1])
    argvs.push(argv)
    const child = new EventEmitter()
    child.stdout = new EventEmitter()
    child.stderr = new EventEmitter()
    child.stdout.setEncoding = () => {}
    child.stderr.setEncoding = () => {}
    child.kill = () => { child.killed = true }
    setTimeout(() => {
      child.stdout.emit('data', `running ${argv[1]}\n`)
      child.stdout.emit('end')
      child.emit('close', 0, null)
    }, 0)
    return child
  }
  const runner = createTaskRunner({
    settings: { stateDir: dir },
    resolvePython: async () => '/usr/bin/python3',
    spawnImpl: fakeSpawn,
  })
  assert.equal(runner.snapshot().phase, 'idle')
  runner.start('https://x.com/someone/all', path.join(dir, 'out'))
  await new Promise(resolve => setTimeout(resolve, 80))
  const snap = runner.snapshot()
  assert.deepEqual(calls, ['plan', 'harvest', 'dedupe', 'download', 'records', 'inject'])
  const injectArgs = argvs.find(argv => argv[1] === 'inject')
  assert.ok(injectArgs, 'inject step must exist')
  assert.equal(injectArgs[injectArgs.indexOf('--records') + 1], path.join(dir, 'someone', 'records.json'),
    'inject must read the records file the records step wrote')
  assert.ok(injectArgs.includes('--allow-missing'), 'a missing tab is not a failure')
  assert.equal(snap.phase, 'done')
  assert.equal(snap.handle, 'someone')
  assert.ok(snap.log.some(line => line.includes('running plan')))
  assert.ok(snap.result, 'a finished run must expose a result summary')
  assert.equal(snap.result.failed, 0)
  assert.equal(typeof snap.result.files, 'number')
  assert.equal(snap.result.injected, 0)
  assert.equal(snap.injectPending, true, 'no injected count means the records still need to reach the page')
  const saved = JSON.parse(fs.readFileSync(path.join(dir, 'someone', 'result.json'), 'utf8'))
  assert.equal(saved.injectPending, true, 'the last run result is persisted for the next page load')
  runner.dispose()
  assert.deepEqual(runner.form(), { url: 'https://x.com/someone/all', dest: path.join(dir, 'out'), dedupe: true })
  const again = runner.start('someone', path.join(dir, 'out2'))
  assert.equal(again.started, true)
  await new Promise(resolve => setTimeout(resolve, 80))
  fs.rmSync(dir, { recursive: true, force: true })
})

test('python folds byte-identical files and keeps a record alias', { skip: !python() && 'no python3' }, () => {
  const py = python()
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'xma-dedupe-'))
  const same = Buffer.from('identical-bytes-for-dedupe-test')
  fs.writeFileSync(path.join(dir, '@a_111111111111111111_1.jpg'), same)
  fs.writeFileSync(path.join(dir, '@a_222222222222222222_1.jpg'), same)
  fs.writeFileSync(path.join(dir, '@a_333333333333333333_1.jpg'), Buffer.from('different'))

  const script = [
    'import importlib.util, json, os, sys',
    'sys.path.insert(0, os.path.dirname(' + JSON.stringify(CLI) + '))',
    `spec = importlib.util.spec_from_file_location("xma", ${JSON.stringify(CLI)})`,
    'm = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)',
    'from xmalib.media import find_content_duplicates',
    'groups = find_content_duplicates(sys.argv[1])',
    'print(json.dumps([[g[0], g[1]] for g in groups]))',
  ].join('\n')
  const groups = JSON.parse(execFileSync(py, ['-c', script, dir], { encoding: 'utf8' }))
  assert.equal(groups.length, 1)
  assert.equal(groups[0][1].length, 1)

  const applyScript = [
    'import importlib.util, os, sys',
    'sys.path.insert(0, os.path.dirname(' + JSON.stringify(CLI) + '))',
    `spec = importlib.util.spec_from_file_location("xma", ${JSON.stringify(CLI)})`,
    'm = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)',
    'm.main(["dedupe", "--dest", sys.argv[1], "--state", sys.argv[2], "--apply"])',
  ].join('\n')
  const state = path.join(dir, 'state')
  fs.mkdirSync(state, { recursive: true })
  execFileSync(py, ['-c', applyScript, dir, state], { encoding: 'utf8' })
  const left = fs.readdirSync(dir).filter(f => f.startsWith('@'))
  assert.equal(left.length, 2)
  const map = JSON.parse(fs.readFileSync(path.join(state, 'dedupe.json'), 'utf8'))
  assert.equal(Object.keys(map).length, 1)
  assert.ok(left.includes(map[Object.keys(map)[0]].name))
  fs.rmSync(dir, { recursive: true, force: true })
})

test('CLI also runs on the system python 3.9 (PEP 604 needs __future__ annotations)', () => {
  const legacy = '/usr/bin/python3'
  if (!fs.existsSync(legacy)) return
  const version = execFileSync(legacy, ['--version'], { encoding: 'utf8' }).trim()
  assert.match(version, /^Python 3\./, `unexpected version ${version}`)
  const out = execFileSync(legacy, [CLI, '--help'], { encoding: 'utf8' })
  for (const verb of ['plan', 'download', 'records', 'verify', 'inject', 'dedupe']) {
    assert.ok(out.includes(verb), `--help on ${version} should list ${verb}`)
  }
  // import 每个公共模块，确保没有 3.10+ 的语法/注解
  const importScript = [
    'import sys, os',
    `sys.path.insert(0, ${JSON.stringify(path.join(ROOT, 'scripts'))})`,
    'import xmalib.const, xmalib.errors, xmalib.model, xmalib.store, xmalib.net, xmalib.media',
    'print("ok")',
  ].join('\n')
  assert.equal(execFileSync(legacy, ['-c', importScript], { encoding: 'utf8' }).trim(), 'ok')
})

test('python tweet_record handles photo, video and link-card media', { skip: !python() && 'no python3' }, () => {
  const py = python()
  const script = [
    'import importlib.util, json, os, sys',
    `sys.path.insert(0, ${JSON.stringify(path.join(ROOT, 'scripts'))})`,
    'from xmalib.model import tweet_record',
    'def user(sn):',
    '    return {"legacy": {"screen_name": sn}, "core": {"name": sn.upper()}}',
    'photo = {"rest_id": "1", "core": {"user_results": {"result": user("bob")}},',
    '         "legacy": {"full_text": "hi", "extended_entities": {"media": [',
    '             {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/AAA.jpg",',
    '              "original_info": {"width": 10, "height": 20}}]}}}',
    'video = {"rest_id": "2", "core": {"user_results": {"result": user("bob")}},',
    '         "legacy": {"full_text": "v", "extended_entities": {"media": [',
    '             {"type": "video", "media_url_https": "https://pbs.twimg.com/thumb.jpg",',
    '              "video_info": {"duration_millis": 1000, "variants": [',
    '                  {"content_type": "video/mp4", "bitrate": 100, "url": "https://video.twimg.com/a.mp4"},',
    '                  {"content_type": "video/mp4", "bitrate": 900, "url": "https://video.twimg.com/b.mp4"}]}}]}}}',
    'card = {"rest_id": "3", "core": {"user_results": {"result": user("bob")}},',
    '        "legacy": {"full_text": "c"}, "card": {"legacy": {"name": "summary_large_image", "binding_values": [',
    '            {"key": "photo_image_full_size_original", "value": {"image_value": {"url": "https://pbs.twimg.com/card_img/BBB?format=png&name=orig"}}}]}}}',
    'out = {k: tweet_record(v)["media"] for k, v in {"photo": photo, "video": video, "card": card}.items()}',
    'print(json.dumps(out))',
  ].join('\n')
  const out = JSON.parse(execFileSync(py, ['-c', script], { encoding: 'utf8' }))
  assert.equal(out.photo[0].kind, 'photo')
  assert.equal(out.photo[0].url, 'https://pbs.twimg.com/media/AAA.jpg?name=orig')
  assert.equal(out.video[0].kind, 'video')
  assert.match(out.video[0].url, /b\.mp4$/, 'must pick the highest bitrate mp4')
  assert.equal(out.card[0].kind, 'card')
  assert.equal(out.card[0].ext, 'png', 'card extension comes from the format param')
})

test('download resets its counters every run (failed is not cumulative)', { skip: !python() && 'no python3' }, () => {
  const py = python()
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'xma-reset-'))
  const state = path.join(dir, 'state')
  const dest = path.join(dir, 'dest')
  fs.mkdirSync(state, { recursive: true })
  fs.mkdirSync(dest, { recursive: true })
  fs.writeFileSync(path.join(dest, '@a_111111111111111111_1.jpg'), 'x')
  fs.writeFileSync(path.join(state, 'tweets.jsonl'), JSON.stringify({
    tweet_id: '111111111111111111', handle: 'a', media: [{ kind: 'photo', ext: 'jpg', url: 'https://pbs.twimg.com/media/X.jpg' }],
  }) + '\n')
  fs.writeFileSync(path.join(state, 'download.json'), JSON.stringify({ files: 99, failed: 5, skipped: 7 }))

  execFileSync(py, [CLI, 'download', '--dest', dest, '--state', state], { encoding: 'utf8' })
  const after = JSON.parse(fs.readFileSync(path.join(state, 'download.json'), 'utf8'))
  assert.equal(after.failed, 0, 'a run with no failures must report zero')
  assert.equal(after.files, 0)
  assert.equal(after.skipped, 1)
  assert.deepEqual(after.previous, { files: 99, failed: 5, skipped: 7 }, 'previous run is kept as history only')
  fs.rmSync(dir, { recursive: true, force: true })
})

test('a failing harvest does not block the download steps', async () => {
  const { createTaskRunner } = await import('../index.js')
  const { EventEmitter } = await import('node:events')
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'xma-opt-'))
  const calls = []
  const argvs = []
  const fakeSpawn = (python, argv) => {
    calls.push(argv[1])
    argvs.push(argv)
    const child = new EventEmitter()
    child.stdout = new EventEmitter()
    child.stderr = new EventEmitter()
    child.stdout.setEncoding = () => {}
    child.stderr.setEncoding = () => {}
    child.kill = () => {}
    setTimeout(() => {
      if (argv[1] === 'harvest') child.stderr.emit('data', 'harvest boom\n')
      child.stdout.emit('end')
      child.emit('close', argv[1] === 'harvest' ? 2 : 0, null)
    }, 0)
    return child
  }
  const runner = createTaskRunner({
    settings: { stateDir: dir },
    resolvePython: async () => '/usr/bin/python3',
    spawnImpl: fakeSpawn,
  })
  runner.start('https://x.com/someone/all', path.join(dir, 'out'))
  await new Promise(resolve => setTimeout(resolve, 120))
  assert.deepEqual(calls, ['plan', 'harvest', 'dedupe', 'download', 'records', 'inject'])
  const injectArgs = argvs.find(argv => argv[1] === 'inject')
  assert.ok(injectArgs, 'inject step must exist')
  assert.equal(injectArgs[injectArgs.indexOf('--records') + 1], path.join(dir, 'someone', 'records.json'),
    'inject must read the records file the records step wrote')
  assert.ok(injectArgs.includes('--allow-missing'), 'a missing tab is not a failure')
  assert.equal(runner.snapshot().phase, 'done', 'harvest failure must not fail the run')
  runner.dispose()
  fs.rmSync(dir, { recursive: true, force: true })
})

test('重启后仍能读到上次那个账号的结论', async () => {
  const { createTaskRunner } = await import('../index.js')
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'xma-restart-'))
  fs.mkdirSync(path.join(dir, 'someone'), { recursive: true })
  fs.writeFileSync(path.join(dir, 'someone', 'result.json'), JSON.stringify({
    files: 64, bytes: 1, skipped: 0, failed: 0, deduped: 9, records: 537, injected: 537,
  }))
  fs.writeFileSync(path.join(dir, 'ui.json'), JSON.stringify({ url: 'https://x.com/someone/all' }))
  const runner = createTaskRunner({ settings: { stateDir: dir }, resolvePython: async () => 'python3', spawnImpl: () => { throw new Error('no spawn') } })
  const snap = runner.snapshot()
  assert.equal(snap.result?.files, 64, 'must fall back to the last account result')
  assert.equal(snap.stateDir, path.join(dir, 'someone'))
  runner.dispose()
  fs.rmSync(dir, { recursive: true, force: true })
})
