"""CLI 子命令包：一个命令一个模块，公共的浏览器脚本注入放到 xmalib.shell。

@module xmalib.commands
"""

from __future__ import annotations

from .dedupe import cmd_dedupe
from .discover import cmd_discover
from .download import cmd_download
from .enumerate import cmd_plan
from .harvest import cmd_harvest
from .inject import cmd_inject
from .records import cmd_records
from .verify import cmd_verify

__all__ = ['cmd_dedupe', 'cmd_discover', 'cmd_download', 'cmd_plan', 'cmd_harvest',
           'cmd_inject', 'cmd_records', 'cmd_verify']
