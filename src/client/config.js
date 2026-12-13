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
