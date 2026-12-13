// dsh-x-media-download — client half.
// 由 scripts/build-client.mjs 从 src/client/*.js 生成；改逻辑请改源码再重新构建。
(function () {
  'use strict';

  // ---- config.js ----
// 插件 id、接口前缀、构建号与阶段文案。
  var PLUGIN_ID = 'dsh-x-media-download';
  var API = '/api/x-media-download';
  var BUILD = '0.3.2';

  var PHASES = {
    idle: { text: '空闲', tone: '' },
    plan: { text: '枚举中', tone: 'busy' },
    download: { text: '下载中', tone: 'busy' },
    records: { text: '写记录', tone: 'busy' },
    done: { text: '已完成', tone: 'on' },
    error: { text: '失败', tone: 'err' },
    stopped: { text: '已停止', tone: 'warn' },
  };

  // ---- format.js ----
// 纯格式化：时间戳 → 界面上的短时间。与网络、组件都无关。
  function formatTime(ms) {
    if (!ms) return '—';
    var d = new Date(ms);
    return d.toLocaleString('zh-CN', {
      hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
    });
  }

  // ---- styles.js ----
// 设置页样式（只用宿主的设计变量，跟随主题）。
  var CSS = [
    '.xmd-page{display:flex;flex-direction:column;gap:12px;max-width:760px;color:var(--dsw-alias-label-primary,#1a1a1a);}',
    '.xmd-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;}',
    '.xmd-title{font-size:18px;font-weight:600;line-height:1.3;margin:0;}',
    '.xmd-sub{font-size:12px;line-height:1.5;color:var(--dsw-alias-label-secondary);margin:4px 0 0;}',
    '.xmd-badge{font-size:11px;padding:3px 9px;border-radius:999px;border:1px solid var(--dsw-alias-border-l1);color:var(--dsw-alias-label-secondary);white-space:nowrap;}',
    '.xmd-badge-on{color:#17803d;border-color:#9bd4b2;background:rgba(23,128,61,.08);}',
    '.xmd-badge-busy{color:#1f5fbf;border-color:#9dc3fa;background:rgba(47,124,246,.10);}',
    '.xmd-badge-warn{color:#b54708;border-color:#e4b97c;background:rgba(229,137,22,.08);}',
    '.xmd-badge-err{color:#d92d20;border-color:#f0a9a2;background:rgba(217,45,32,.08);}',
    '.xmd-card{border:1px solid var(--dsw-alias-border-l1);border-radius:12px;background:var(--dsw-alias-bg-layer-1);padding:14px;display:flex;flex-direction:column;gap:12px;}',
    '.xmd-field{display:flex;flex-direction:column;gap:5px;}',
    '.xmd-label{font-size:12px;font-weight:600;display:flex;align-items:center;gap:6px;}',
    '.xmd-req{color:#d92d20;font-weight:400;}',
    '.xmd-hint{font-size:11px;line-height:1.5;color:var(--dsw-alias-label-secondary);font-weight:400;}',
    '.xmd-input{width:100%;box-sizing:border-box;height:34px;border:1px solid var(--dsw-alias-border-l1);border-radius:8px;background:var(--dsw-alias-bg-base);color:var(--dsw-alias-label-primary);font-size:12.5px;padding:0 10px;outline:none;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;}',
    '.xmd-input:focus{border-color:var(--dsw-alias-brand-primary,#2f7cf6);}',
    '.xmd-input-bad{border-color:#e06a60;}',
    '.xmd-actions{display:flex;gap:7px;flex-wrap:wrap;align-items:center;}',
    '.xmd-btn{appearance:none;-webkit-appearance:none;height:32px;padding:0 14px;border-radius:7px;font:inherit;font-size:12.5px;font-weight:500;cursor:pointer;border:1px solid transparent;white-space:nowrap;}',
    '.xmd-btn:disabled{opacity:.5;cursor:default;}',
    '.xmd-btn-primary{background:#2f7cf6;color:#fff;-webkit-text-fill-color:#fff;border-color:#2f7cf6;}',
    '.xmd-btn-danger{background:var(--dsw-alias-bg-base);border-color:#e06a60;color:#d92d20;-webkit-text-fill-color:#d92d20;}',
    '.xmd-btn-ghost{background:var(--dsw-alias-bg-base);border-color:var(--dsw-alias-border-l1);color:var(--dsw-alias-label-primary);-webkit-text-fill-color:var(--dsw-alias-label-primary);}',
    '.xmd-error{font-size:11.5px;line-height:1.5;color:#d92d20;}',
    '.xmd-status{font-size:11.5px;line-height:1.5;color:var(--dsw-alias-label-secondary);min-height:17px;}',
    '.xmd-rows{display:flex;flex-direction:column;gap:5px;}',
    '.xmd-row{display:flex;align-items:baseline;gap:10px;font-size:12.5px;line-height:1.6;}',
    '.xmd-k{flex:none;width:84px;color:var(--dsw-alias-label-secondary);font-size:12px;}',
    '.xmd-v{flex:1;min-width:0;word-break:break-all;}',
    '.xmd-code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;background:var(--dsw-alias-bg-base);border:1px solid var(--dsw-alias-border-l1);border-radius:6px;padding:1px 6px;}',
    '.xmd-pre{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:10.5px;line-height:1.5;white-space:pre-wrap;word-break:break-all;max-height:180px;overflow:auto;border:1px solid var(--dsw-alias-border-l1);border-radius:8px;padding:8px;background:var(--dsw-alias-bg-base);margin:0;color:var(--dsw-alias-label-secondary);}',
    '.xmd-live{display:flex;align-items:center;gap:8px;font-size:12.5px;color:var(--dsw-alias-label-primary);background:rgba(77,107,254,.08);border:1px solid rgba(77,107,254,.28);border-radius:10px;padding:9px 12px;}',
    '.xmd-live-dot{width:7px;height:7px;border-radius:50%;background:#4d6bfe;animation:xmd-pulse 1.2s ease-in-out infinite;}',
    '@keyframes xmd-pulse{0%,100%{opacity:1}50%{opacity:.25}}',
    '.xmd-banner{border:1px solid #9bd4b2;border-radius:12px;background:rgba(23,128,61,.07);padding:12px 14px;display:flex;flex-direction:column;gap:5px;}',
    '.xmd-banner-warn{border-color:#e4b97c;background:rgba(229,137,22,.08);}',
    '.xmd-banner-title{font-size:13.5px;font-weight:600;}',
    '.xmd-banner-sub{font-size:11.5px;line-height:1.6;color:var(--dsw-alias-label-secondary);}',
    '.xmd-check{display:flex;align-items:center;gap:7px;font-size:12.5px;cursor:pointer;}',
    '.xmd-check input{width:14px;height:14px;margin:0;accent-color:#2f7cf6;cursor:pointer;}',
    '.xmd-foot{display:flex;gap:10px;flex-wrap:wrap;align-items:center;font-size:11px;color:var(--dsw-alias-label-secondary);}',
  ].join('\n');

  // ---- api.js ----
// 设置页与宿主路由之间的唯一通道。
  async function api(path, options) {
    var opts = options || {};
    var init = { method: opts.method || 'GET', headers: {} };
    if (opts.body) {
      init.headers['content-type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    var response = await fetch(API + path, init);
    var text = await response.text();
    var data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (e) { data = { raw: text.slice(0, 300) }; }
    if (!response.ok) throw new Error(data.error || ('HTTP ' + response.status));
    return data;
  }

  // ---- components.js ----
// 纯展示组件：Row + Page。不碰网络、不碰存储。
  function createComponents(React) {
    var h = React.createElement;
    var useState = React.useState;
    var useEffect = React.useEffect;
    var useRef = React.useRef;

    function Row(props) {
      return h('div', { className: 'xmd-row' },
        h('span', { className: 'xmd-k' }, props.k),
        h('span', { className: 'xmd-v' }, props.children != null ? props.children : '—')
      );
    }

    function Page() {
      var dataState = useState(null);
      var data = dataState[0], setData = dataState[1];
      var urlState = useState('');
      var url = urlState[0], setUrl = urlState[1];
      var destState = useState('');
      var dest = destState[0], setDest = destState[1];
      var errorState = useState('');
      var error = errorState[0], setError = errorState[1];
      var busyState = useState('');
      var busy = busyState[0], setBusy = busyState[1];
      var noteState = useState('');
      var note = noteState[0], setNote = noteState[1];
      var dedupeState = useState(true);
      var dedupe = dedupeState[0], setDedupe = dedupeState[1];
      var timer = useRef(null);

      function applyData(d) {
        setData(d);
        var form = d.form || {};
        setUrl(function (prev) { return prev || form.url || ''; });
        setDest(function (prev) { return prev || form.dest || ''; });
        if (form.dedupe !== undefined) setDedupe(Boolean(form.dedupe));
      }

      function load() {
        return api('/status')
          .then(applyData)
          .catch(function (e) { setError(e && e.message ? e.message : String(e)); });
      }

      useEffect(function () {
        load();
        return function () { if (timer.current) clearInterval(timer.current); };
      }, []);

      var phase = (data && data.task && data.task.phase) || 'idle';
      var ACTIVE = ['plan', 'harvest', 'dedupe', 'download', 'records', 'inject'];
      var running = ACTIVE.indexOf(phase) > -1;
      var PHASE_LABEL = { plan: '枚举中', harvest: '补齐页面帖子', dedupe: '合并重复图片', download: '下载中', records: '生成记录', inject: '写入页面记录' };
      var injectPending = Boolean(data && data.task && data.task.injectPending);

      useEffect(function () {
        if (timer.current) { clearInterval(timer.current); timer.current = null; }
        if (!running && !injectPending) return undefined;
        timer.current = setInterval(function () {
          api('/status').then(applyData).catch(function () {});
        }, 2000);
        return function () { if (timer.current) clearInterval(timer.current); };
      }, [running, injectPending]);

      function start() {
        setError('');
        setNote('');
        if (!url.trim()) { setError('账号主页链接必填'); return; }
        if (!dest.trim()) { setError('下载目录必填'); return; }
        setBusy('start');
        api('/run', { method: 'POST', body: { url: url.trim(), dest: dest.trim(), dedupe: dedupe } })
          .then(function () { setNote('已开始：先枚举，再下载，最后写记录'); return load(); })
          .catch(function (e) { setError(e && e.message ? e.message : String(e)); })
          .finally(function () { setBusy(''); });
      }

      function stop() {
        setBusy('stop');
        api('/stop', { method: 'POST', body: {} })
          .then(function (r) { setNote(r && r.stopped ? '已请求停止' : '当前没有在跑的任务'); return load(); })
          .catch(function (e) { setError(e && e.message ? e.message : String(e)); })
          .finally(function () { setBusy(''); });
      }

      function reveal() {
        setBusy('reveal');
        api('/reveal', { method: 'POST', body: {} })
          .then(function () { setNote('已在 Finder 中打开'); })
          .catch(function (e) { setError(e && e.message ? e.message : String(e)); })
          .finally(function () { setBusy(''); });
      }

      var meta = PHASES[phase] || PHASES.idle;
      var task = (data && data.task) || {};
      var summary = (data && data.summary) || {};
      var result = task.result || null;
      var progress = task.progress || null;

      return h('div', { className: 'xmd-page' },
        h('div', { className: 'xmd-head' },
          h('div', null,
            h('h2', { className: 'xmd-title' }, 'X 媒体下载'),
            h('p', { className: 'xmd-sub' },
              '填账号主页链接和下载目录，剩下的交给它：枚举 /all（转推取原帖）→ 串行下载 → 写入页面 ✓ 记录（写完刷新 X 页面生效）。')
          ),
          h('span', { className: 'xmd-badge' + (meta.tone ? ' xmd-badge-' + meta.tone : '') }, meta.text)
        ),

        h('div', { className: 'xmd-card' },
          h('div', { className: 'xmd-field' },
            h('label', { className: 'xmd-label' }, '账号主页链接', h('span', { className: 'xmd-req' }, '必填')),
            h('input', {
              className: 'xmd-input' + (error && !url.trim() ? ' xmd-input-bad' : ''),
              value: url,
              placeholder: 'https://x.com/xuanbaoer9178/all',
              spellCheck: false,
              onChange: function (e) { setUrl(e.target.value); },
            }),
            h('span', { className: 'xmd-hint' }, '带 /all 的主页；只写账号名也行')
          ),
          h('div', { className: 'xmd-field' },
            h('label', { className: 'xmd-label' }, '下载目录', h('span', { className: 'xmd-req' }, '必填')),
            h('input', {
              className: 'xmd-input' + (error && !dest.trim() ? ' xmd-input-bad' : ''),
              value: dest,
              placeholder: '/Volumes/Twitter/twitter-2026121301',
              spellCheck: false,
              onChange: function (e) { setDest(e.target.value); },
            }),
            h('span', { className: 'xmd-hint' }, '绝对路径；外置盘请写挂载后的路径')
          ),
          h('label', { className: 'xmd-check' },
            h('input', {
              type: 'checkbox', checked: dedupe,
              onChange: function (e) { setDedupe(e.target.checked); },
            }),
            '相同图片只保留一份（按内容去重，后来的推文指向已有文件）'
          ),
          h('div', { className: 'xmd-actions' },
            h('button', {
              type: 'button', className: 'xmd-btn xmd-btn-primary',
              disabled: running || busy === 'start', onClick: start,
            }, running ? '正在跑…' : (phase === 'done' ? '再跑一次' : '开始下载')),
            h('button', {
              type: 'button', className: 'xmd-btn xmd-btn-danger',
              disabled: !running || busy === 'stop', onClick: stop,
            }, '停止'),
          ),
          error ? h('div', { className: 'xmd-error' }, error) : null,
          note ? h('div', { className: 'xmd-status' }, note) : null
        ),

        result ? h('div', { className: 'xmd-banner' + (result.failed ? ' xmd-banner-warn' : ' xmd-banner-ok') },
          h('div', { className: 'xmd-banner-title' },
            result.failed ? '⚠️ 下完了，但有 ' + result.failed + ' 个失败' : '✅ 全部下完了'),
          h('div', { className: 'xmd-banner-sub' },
            '本次新增 ' + (result.files || 0) + ' 个文件 · ' + ((result.bytes || 0) / 1e6).toFixed(1) + 'MB' +
            ' · 跳过 ' + (result.skipped || 0) + ' 个已在盘' +
            ' · 去重折叠 ' + (result.deduped || 0) + ' 个' +
            ' · 失败 ' + (result.failed || 0) + ' 个'),
          h('div', { className: 'xmd-banner-sub' },
            result.injected > 0
              ? '已在 X 页面标记 ' + result.injected + ' 条为已下载（刷新页面即见 ✓）'
              : (result.injectPending
                ? '还没打开该账号的 X 页面：打开后会自动补标记，不用再点任何按钮'
                : 'X 页面暂无需要补写的记录'))
        ) : null,

        running ? h('div', { className: 'xmd-live' },
          h('span', { className: 'xmd-live-dot' }),
          h('span', null, '正在' + (PHASE_LABEL[phase] || phase) +
            (progress ? '：已下载 ' + (progress.files || 0) + ' 个 · ' +
              ((progress.bytes || 0) / 1e6).toFixed(1) + 'MB' +
              ((progress.failed || 0) > 0 ? ' · 失败 ' + progress.failed + ' 个' : '') : '…'))
        ) : null,

        h('div', { className: 'xmd-card' },
          h('div', { className: 'xmd-rows' },
            h(Row, { k: '账号' }, task.handle ? '@' + task.handle : (summary.handle ? '@' + summary.handle : '还没跑过')),
            h(Row, { k: '下载目录' }, task.dest ? h('span', { className: 'xmd-code' }, task.dest) : '—'),
            h(Row, { k: '已枚举' },
              (summary.tweets != null ? summary.tweets + ' 帖 · ' : '') +
              (summary.media != null ? summary.media + ' 个媒体' : '—')),
            h(Row, { k: '记录 / 本次失败' },
              (summary.records != null ? summary.records + ' 条记录' : '—') + ' · ' +
              (summary.failures != null ? summary.failures + ' 个失败' : '—')),
            h(Row, { k: '更新时间' }, formatTime(summary.updatedAt))
          ),
          task.log && task.log.length
            ? h('pre', { className: 'xmd-pre' }, task.log.slice(-14).join('\n'))
            : null,
          task.error ? h('div', { className: 'xmd-error' }, task.error) : null
        ),

        h('div', { className: 'xmd-foot' },
          h('span', null, '状态目录 '),
          h('span', { className: 'xmd-code' }, (data && data.stateDir) || '—'),
          h('button', {
            type: 'button', className: 'xmd-btn xmd-btn-ghost',
            disabled: busy === 'reveal', onClick: reveal,
          }, '打开'),
          h('span', null, '· Python '),
          h('span', null, (data && data.python) || '未找到带 yt-dlp 的解释器')
        )
      );
    }

    return { Page: Page };
  }

  // ---- bootstrap.js ----
// 把 Page 注册进 settings.section。
  if (typeof globalThis !== 'undefined') {
    globalThis.__X_MEDIA_DOWNLOAD_INTERNALS__ = { createComponents: createComponents, BUILD: BUILD };
  }

  if (typeof window !== 'undefined' && window.__ModuleLoader__ && typeof window.__ModuleLoader__.load === 'function') {
    window.__ModuleLoader__.load({
      id: PLUGIN_ID,
      factory: function (require) {
        return {
          inject: ['slots'],
          apply: function (ctx) {
            var React = require('react');
            var components = createComponents(React);

            ctx.effect(function () {
              var style = document.createElement('style');
              style.setAttribute('data-plugin', PLUGIN_ID);
              style.textContent = CSS;
              document.head.appendChild(style);
              return function () { if (style.parentNode) style.parentNode.removeChild(style); };
            }, 'x-media-download: stylesheet');

            ctx.slots.inject('settings.section', function () {
              return ctx.slots.register({
                name: 'settings.section',
                id: 'x-media-download',
                order: 21,
                label: function () { return 'X 媒体下载'; },
              }, components.Page);
            });
          },
        };
      },
    });
  }

})();
