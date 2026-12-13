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

