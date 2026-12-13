"""dedupe：按内容合并同一张图。

@module xmalib.commands.dedupe
"""

from __future__ import annotations

import json
import os

from ..const import NAME_RE
from ..media import find_content_duplicates
from ..store import (load_dedupe,
                     save_dedupe)


def cmd_dedupe(args) -> int:
    dest = args.dest
    groups = find_content_duplicates(dest)
    mapping = load_dedupe(args.state)
    removed, saved = 0, 0
    for keep, extras in groups:
        for fn in extras:
            m = NAME_RE.match(fn)
            path = os.path.join(dest, fn)
            size = os.path.getsize(path)
            if args.apply:
                os.remove(path)
                removed += 1
                saved += size
            mapping[m.group(2)] = {"name": keep, "bytes": os.path.getsize(os.path.join(dest, keep))}
    if args.apply:
        save_dedupe(args.state, mapping)
    print(json.dumps({"groups": len(groups), "extra": sum(len(e) for _k, e in groups),
                      "removed": removed, "saved_mb": round(saved / 1e6, 2),
                      "apply": bool(args.apply)}, ensure_ascii=False))
    return 0
