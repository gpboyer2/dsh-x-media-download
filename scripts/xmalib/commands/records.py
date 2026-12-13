"""records：把目录里的文件反推成记录表。

@module xmalib.commands.records
"""

from __future__ import annotations

import json
import os

from ..const import NAME_RE
from ..store import (load_dedupe,
                     save_json)


def build_records(dest: str):
    import datetime
    records = {}
    for fn in sorted(os.listdir(dest)):
        if fn.startswith("._") or fn.endswith(".part"):
            continue
        m = NAME_RE.match(fn)
        if not m:
            continue
        handle, tweet_id, _seq, _ext = m.groups()
        path = os.path.join(dest, fn)
        stat = os.stat(path)
        rec = records.setdefault(tweet_id, {
            "tweetId": tweet_id, "handle": handle, "kind": "post",
            "files": [], "savedAt": None, "source": "browser",
        })
        rec["files"].append({"name": fn, "bytes": stat.st_size})
        stamp = datetime.datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
        if not rec["savedAt"] or stamp < rec["savedAt"]:
            rec["savedAt"] = stamp
    for rec in records.values():
        rec["files"].sort(key=lambda f: f["name"])
    return records


def cmd_records(args) -> int:
    records = build_records(args.dest)
    # tweets whose file was folded into an identical one keep a record that
    # points at the surviving file, so the page still shows ✓
    aliases = load_dedupe(args.state)
    for tweet_id, ref in aliases.items():
        if tweet_id in records or not ref.get("name"):
            continue
        if not os.path.exists(os.path.join(args.dest, ref["name"])):
            continue
        alias_match = NAME_RE.match(ref["name"])
        records[tweet_id] = {
            "tweetId": tweet_id, "handle": alias_match.group(1) if alias_match else "",
            "kind": "post", "files": [{"name": ref["name"], "bytes": ref.get("bytes") or 0}],
            "savedAt": None, "source": "browser", "aliasOf": ref["name"],
        }
    out = os.path.expanduser(args.out)
    save_json(out, records)
    print(json.dumps({"records": len(records),
                      "files": sum(len(r["files"]) for r in records.values()),
                      "out": out}, ensure_ascii=False))
    return 0
