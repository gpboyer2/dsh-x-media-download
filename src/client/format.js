// 纯格式化：时间戳 → 界面上的短时间。与网络、组件都无关。
  function formatTime(ms) {
    if (!ms) return '—';
    var d = new Date(ms);
    return d.toLocaleString('zh-CN', {
      hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
    });
  }
