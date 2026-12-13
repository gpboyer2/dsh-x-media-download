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
