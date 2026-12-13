// dsh-x-media-archive — client half.
// 设置 → X 媒体归档：一屏看清「装没装好、状态目录在哪、上次枚举到哪、还剩多少」。
(function () {
  'use strict';

  var PLUGIN_ID = 'dsh-x-media-archive';
  var API = '/api/x-media-archive';
  var BUILD = '0.2.0';

  var CSS = [
    '.xma-page{display:flex;flex-direction:column;gap:12px;max-width:760px;color:var(--dsw-alias-label-primary,#1a1a1a);}',
    '.xma-head{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;}',
    '.xma-title{font-size:18px;font-weight:600;line-height:1.3;margin:0;}',
    '.xma-sub{font-size:12px;line-height:1.5;color:var(--dsw-alias-label-secondary);margin:4px 0 0;}',
    '.xma-badge{font-size:11px;padding:3px 9px;border-radius:999px;border:1px solid var(--dsw-alias-border-l1);color:var(--dsw-alias-label-secondary);white-space:nowrap;}',
    '.xma-badge-on{color:#17803d;border-color:#9bd4b2;background:rgba(23,128,61,.08);}',
    '.xma-badge-warn{color:#b54708;border-color:#e4b97c;background:rgba(229,137,22,.08);}',
    '.xma-card{border:1px solid var(--dsw-alias-border-l1);border-radius:12px;background:var(--dsw-alias-bg-layer-1);padding:14px;display:flex;flex-direction:column;gap:8px;}',
    '.xma-card-title{font-size:12px;font-weight:600;color:var(--dsw-alias-label-secondary);text-transform:none;letter-spacing:0;}',
    '.xma-row{display:flex;align-items:baseline;gap:10px;font-size:12.5px;line-height:1.6;}',
    '.xma-k{flex:none;width:92px;color:var(--dsw-alias-label-secondary);font-size:12px;}',
    '.xma-v{flex:1;min-width:0;word-break:break-all;}',
    '.xma-code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;background:var(--dsw-alias-bg-base);border:1px solid var(--dsw-alias-border-l1);border-radius:6px;padding:1px 6px;}',
    '.xma-ok{color:#17803d;}',
    '.xma-warn{color:#b54708;}',
    '.xma-err{color:#d92d20;}',
    '.xma-actions{display:flex;gap:7px;flex-wrap:wrap;}',
    '.xma-btn{appearance:none;-webkit-appearance:none;height:30px;padding:0 12px;border-radius:7px;font:inherit;font-size:12px;font-weight:500;cursor:pointer;border:1px solid transparent;white-space:nowrap;}',
    '.xma-btn:disabled{opacity:.5;cursor:default;}',
    '.xma-btn-primary{background:#2f7cf6;color:#fff;-webkit-text-fill-color:#fff;border-color:#2f7cf6;}',
    '.xma-btn-ghost{background:var(--dsw-alias-bg-base);border-color:var(--dsw-alias-border-l1);color:var(--dsw-alias-label-primary);-webkit-text-fill-color:var(--dsw-alias-label-primary);}',
    '.xma-status{font-size:11.5px;line-height:1.5;color:var(--dsw-alias-label-secondary);min-height:17px;}',
    '.xma-list{margin:0;padding-left:16px;font-size:12.5px;line-height:1.7;color:var(--dsw-alias-label-primary);}',
    '.xma-list code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;}',
    '.xma-hint{font-size:11.5px;line-height:1.6;color:var(--dsw-alias-label-secondary);}',
  ].join('\n');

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

  function formatTime(ms) {
    if (!ms) return '从未';
    var d = new Date(ms);
    return d.toLocaleString('zh-CN', {
      hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
    });
  }

  function createComponents(React) {
    var h = React.createElement;
    var useState = React.useState;
    var useEffect = React.useEffect;

    function Row(props) {
      return h('div', { className: 'xma-row' },
        h('span', { className: 'xma-k' }, props.k),
        h('span', { className: 'xma-v' + (props.tone ? ' xma-' + props.tone : '') },
          props.children != null ? props.children : '—')
      );
    }

    function Page() {
      var dataState = useState(null);
      var data = dataState[0], setData = dataState[1];
      var busyState = useState('');
      var busy = busyState[0], setBusy = busyState[1];
      var statusState = useState('');
      var status = statusState[0], setStatus = statusState[1];
      var errorState = useState('');
      var error = errorState[0], setError = errorState[1];

      function load() {
        setBusy('load');
        setError('');
        return api('/status')
          .then(function (d) { setData(d); })
          .catch(function (e) { setError(e && e.message ? e.message : String(e)); })
          .finally(function () { setBusy(''); });
      }

      useEffect(function () { load(); }, []);

      function reveal() {
        setBusy('reveal');
        setStatus('');
        return api('/reveal', { method: 'POST', body: {} })
          .then(function () { setStatus('已在 Finder 中打开状态目录'); })
          .catch(function (e) { setStatus('打开失败：' + (e && e.message ? e.message : String(e))); })
          .finally(function () { setBusy(''); });
      }

      if (!data && !error) {
        return h('div', { className: 'xma-page' },
          h('div', { className: 'xma-head' },
            h('div', null,
              h('h2', { className: 'xma-title' }, 'X 媒体归档'),
              h('p', { className: 'xma-sub' }, '正在读取插件状态…')
            )
          )
        );
      }

      if (error && !data) {
        return h('div', { className: 'xma-page' },
          h('div', { className: 'xma-head' },
            h('div', null,
              h('h2', { className: 'xma-title' }, 'X 媒体归档'),
              h('p', { className: 'xma-sub xma-err' }, '读取失败：' + error)
            )
          ),
          h('div', { className: 'xma-actions' },
            h('button', {
              type: 'button', className: 'xma-btn xma-btn-ghost',
              disabled: busy === 'load', onClick: load,
            }, '重试')
          )
        );
      }

      var summary = data.summary || {};
      var ready = data.tools && data.tools.length >= 5;
      return h('div', { className: 'xma-page' },
        h('div', { className: 'xma-head' },
          h('div', null,
            h('h2', { className: 'xma-title' }, 'X 媒体归档'),
            h('p', { className: 'xma-sub' },
              '把一个 X 账号的全部媒体枚举、下载、回写油猴记录并验收。v' + (data.version || BUILD) +
              ' · 技能 ' + (data.skill ? '已注册' : '缺失') + ' · 工具 ' + ((data.tools || []).length) + '/5')
          ),
          h('span', { className: 'xma-badge ' + (ready ? 'xma-badge-on' : 'xma-badge-warn') },
            ready ? '就绪' : '未就绪')
        ),

        h('div', { className: 'xma-card' },
          h('div', { className: 'xma-card-title' }, '运行环境'),
          h(Row, { k: 'Python' },
            data.python
              ? h('span', null, h('span', { className: 'xma-code' }, data.python), '（已装 yt-dlp）')
              : h('span', { className: 'xma-warn' }, '没找到带 yt-dlp 的 python3，读不到 Chrome 登录态')
          ),
          h(Row, { k: '状态目录' }, h('span', { className: 'xma-code' }, data.stateDir || '—')),
          h(Row, { k: '工具' },
            (data.tools || []).length
              ? h('span', null, (data.tools || []).join('、'))
              : h('span', { className: 'xma-warn' }, '未注册')
          )
        ),

        h('div', { className: 'xma-card' },
          h('div', { className: 'xma-card-title' }, '上次枚举'),
          h(Row, { k: '账号' }, summary.handle ? '@' + summary.handle : '还没跑过 plan'),
          h(Row, { k: '帖 / 媒体' },
            summary.tweets != null ? (summary.tweets + ' 帖 · ' + (summary.media || 0) + ' 个媒体') : '—'),
          h(Row, { k: '翻页' },
            summary.pages != null ? (summary.pages + ' 页' + (summary.done ? '（已到底）' : '（未到底）')) : '—'),
          h(Row, { k: '记录 / 失败' },
            (summary.records != null ? summary.records + ' 条记录' : '—') + ' · ' +
            (summary.failures != null ? summary.failures + ' 个失败' : '—'),
            { tone: summary.failures ? 'warn' : null }),
          h(Row, { k: '更新时间' }, formatTime(summary.updatedAt))
        ),

        h('div', { className: 'xma-card' },
          h('div', { className: 'xma-card-title' }, '怎么用'),
          h('ul', { className: 'xma-list' },
            h('li', null, '直接说「把这个账号的媒体全下下来」，或给一条 ', h('code', null, 'https://x.com/<账号>/all')),
            h('li', null, '模型会先 ', h('code', null, 'x_media_plan'), ' 报账（帖数/媒体数/缺口/空间），你点头后再下'),
            h('li', null, '下完用 ', h('code', null, 'x_media_records'), ' + ', h('code', null, 'x_media_inject'), ' 把 ✓ 写回页面'),
            h('li', null, '状态、游标、失败清单都只写在上面的状态目录里，不会落 /tmp')
          ),
          h('div', { className: 'xma-hint' },
            '注入记录需要那个 X 标签页在前台且已登录；下载目标目录每次由你指定，不默认。')
        ),

        h('div', { className: 'xma-actions' },
          h('button', {
            type: 'button', className: 'xma-btn xma-btn-primary',
            disabled: busy === 'load', onClick: load,
          }, busy === 'load' ? '刷新中…' : '刷新状态'),
          h('button', {
            type: 'button', className: 'xma-btn xma-btn-ghost',
            disabled: busy === 'reveal', onClick: reveal,
          }, '在 Finder 中打开状态目录')
        ),
        status ? h('div', { className: 'xma-status' }, status) : null
      );
    }

    return { Page: Page };
  }

  if (typeof globalThis !== 'undefined') {
    globalThis.__X_MEDIA_ARCHIVE_INTERNALS__ = { createComponents: createComponents, BUILD: BUILD };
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
            }, 'x-media-archive: stylesheet');

            ctx.slots.inject('settings.section', function () {
              return ctx.slots.register({
                name: 'settings.section',
                id: 'x-media-archive',
                order: 21,
                label: function () { return 'X 媒体归档'; },
              }, components.Page);
            });
          },
        };
      },
    });
  }
})();
