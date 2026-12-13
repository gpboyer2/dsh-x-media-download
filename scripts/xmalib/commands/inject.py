"""inject：把记录写进已登录的 X 标签页。

@module xmalib.commands.inject
"""

from __future__ import annotations

import base64
import json
import os
import sys

from ..errors import XmaError
from ..store import (load_json, log)
from ..shell import find_tab, run_js


FIND_TAB = """tell application id "com.google.Chrome"
set found to ""
repeat with i from 1 to count of windows
  repeat with j from 1 to count of tabs of window i
    if (URL of tab j of window i) contains "{needle}" then
      set found to (i as string) & "," & (j as string)
      exit repeat
    end if
  end repeat
  if found is not "" then exit repeat
end repeat
return found
end tell"""


INJECT_JS = """(function(){var b='{b64}';var s=atob(b);var u=decodeURIComponent(escape(s));
var d=JSON.parse(u);var k='xmd_records_v1';var cur={};
try{cur=JSON.parse(localStorage.getItem(k)||'{}')}catch(e){cur={}}
var n=0;for(var id in d){cur[id]=d[id];n++}
localStorage.setItem(k,JSON.stringify(cur));
try{window.postMessage({source:'dsh-x-media-download',type:'merge-records',records:d},location.origin)}catch(e){}
document.title='XMD '+n+' new / '+Object.keys(cur).length+' total';
return n})()"""


def cmd_inject(args) -> int:
    if sys.platform != "darwin":
        raise XmaError("inject uses AppleScript and only works on macOS")
    records = load_json(os.path.expanduser(args.records), {})
    ids = sorted(records)
    if not ids:
        raise XmaError(f"no records in {args.records}")
    injected = 0
    for start in range(0, len(ids), args.chunk):
        batch = {tid: records[tid] for tid in ids[start:start + args.chunk]}
        b64 = base64.b64encode(json.dumps(batch, ensure_ascii=False).encode()).decode()
        js = INJECT_JS.replace("{b64}", b64)
        target = find_tab(args.url_contains)
        if not target:
            # localStorage 是同源共享的：没开这个账号的页面，也可以写进任意一个 X 标签页
            target = find_tab("x.com")
        if not target and getattr(args, "allow_missing", False):
            print(json.dumps({"injected": 0, "reason": "no-tab", "needle": args.url_contains},
                             ensure_ascii=False))
            return 0
        if not target:
            raise XmaError(
                f"no Chrome tab whose URL contains {args.url_contains!r}; open the profile "
                "(and stay logged in) first, or pass --url-contains"
            )
        window, tab = target.split(",")
        count = run_js(window, tab, js)
        injected += int(count or 0)
        log(f"chunk {start // args.chunk + 1}: +{count} (total {injected})")
    print(json.dumps({"injected": injected, "chunks": (len(ids) + args.chunk - 1) // args.chunk,
                      "records": len(ids)}, ensure_ascii=False))
    return 0
