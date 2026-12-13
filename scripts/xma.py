#!/usr/bin/env python3
"""xma — X media archive toolkit.

真正的实现在 xmalib 里：
    xmalib/const.py     常量（UA、query id 表、features、正则）
    xmalib/errors.py    错误类型与 429 退避
    xmalib/model.py     推文 → 记录、媒体挑选、时间线解析
    xmalib/store.py     状态与磁盘（原子 JSON、游标、去重映射）
    xmalib/net.py       网络与鉴权（复用浏览器登录态）
    xmalib/media.py     下载与按内容去重
    xmalib/commands.py  各个子命令
    xmalib/cli.py       参数解析与入口

这个文件只负责把入口接到 cli.main()，方便 `python3 scripts/xma.py ...` 照旧调用。
"""

from __future__ import annotations

import sys

from xmalib.cli import main

if __name__ == "__main__":
    sys.exit(main())
