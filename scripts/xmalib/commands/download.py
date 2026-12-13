"""download：串行下载、跳过已在盘、去重映射。

@module xmalib.commands.download
"""

from __future__ import annotations

import json
import os
import random
import time
import urllib.parse

from ..errors import XmaError
from ..media import _find_same_content, download_one
from ..model import media_name
from ..store import (existing_pairs, free_gb, fresh_counters, load_dedupe,
                     load_json, log, read_tweets, save_dedupe, save_json, state_paths)


def cmd_download(args) -> int:
    rows = read_tweets(args.state)
    if not rows:
        raise XmaError(f"no tweets in {args.state}; run `xma.py plan` first")
    os.makedirs(args.dest, exist_ok=True)
    skip_ids = set()
    if args.skip_ids and os.path.exists(os.path.expanduser(args.skip_ids)):
        with open(os.path.expanduser(args.skip_ids), "r", encoding="utf-8") as fh:
            skip_ids = {line.strip() for line in fh if line.strip()}
    jobs, seen = [], set()
    for rec in rows:
        if rec["tweet_id"] in skip_ids:
            continue
        for idx, m in enumerate(rec["media"], 1):
            key = (rec["tweet_id"], idx)
            if key in seen:
                continue
            seen.add(key)
            jobs.append((rec, idx, m))
    previous = load_json(os.path.join(args.state, "download.json"), {}) or {}
    state = fresh_counters(previous)
    save_json(os.path.join(args.state, "download.json"), state)
    on_disk = existing_pairs(args.dest)
    log(f"jobs={len(jobs)} skip_ids={len(skip_ids)} on_disk={len(on_disk)} free={free_gb(args.dest):.1f}GB")
    since_rest = state.get("since_rest", 0)
    for n, (rec, idx, m) in enumerate(jobs, 1):
        path = os.path.join(args.dest, media_name(rec["handle"], rec["tweet_id"], idx, m["ext"]))
        if (rec["tweet_id"], idx) in on_disk or (os.path.exists(path) and os.path.getsize(path) > 0):
            state["skipped"] += 1
            continue
        if os.path.exists(path + ".part"):
            os.remove(path + ".part")
        attempt = 0
        while True:
            attempt += 1
            try:
                written = download_one(m["url"], path)
                if args.dedupe_content:
                    same = _find_same_content(args.dest, path)
                    if same:
                        os.remove(path)
                        mapping = load_dedupe(args.state)
                        mapping[rec["tweet_id"]] = {"name": same,
                                                    "bytes": os.path.getsize(os.path.join(args.dest, same))}
                        save_dedupe(args.state, mapping)
                        state["deduped"] = state.get("deduped", 0) + 1
                        save_json(os.path.join(args.state, "download.json"), state)
                        log(f"[{n}/{len(jobs)}] same as {same} — folded")
                        break
                state["files"] += 1
                state["bytes"] += written
                since_rest += 1
                state["since_rest"] = since_rest
                save_json(os.path.join(args.state, "download.json"), state)
                log(f"[{n}/{len(jobs)}] ok {os.path.basename(path)} {written/1e6:.1f}MB")
                break
            except urllib.error.HTTPError as exc:
                host = urllib.parse.urlsplit(m["url"]).hostname or ""
                if exc.code in (401, 403) and "twimg.com" not in host:
                    raise XmaError(
                        f"X session rejected the download (HTTP {exc.code}) — stop and re-login"
                    ) from exc
                log(f"fail {os.path.basename(path)} HTTP {exc.code} (attempt {attempt})")
                with open(state_paths(args.state)["failures"], "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"name": os.path.basename(path), "url": m["url"],
                                         "err": f"HTTP {exc.code}", "t": time.time()}) + "\n")
                state["failed"] += 1
                save_json(os.path.join(args.state, "download.json"), state)
                if attempt >= args.retries:
                    break
                time.sleep(random.uniform(5, 12))
            except Exception as exc:  # network hiccups, unplugged disk, ...
                log(f"fail {os.path.basename(path)} {type(exc).__name__}: {exc}")
                with open(state_paths(args.state)["failures"], "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"name": os.path.basename(path), "url": m["url"],
                                         "err": f"{type(exc).__name__}: {exc}",
                                         "t": time.time()}) + "\n")
                state["failed"] += 1
                save_json(os.path.join(args.state, "download.json"), state)
                if attempt >= args.retries:
                    break
                time.sleep(random.uniform(5, 12))
        if since_rest >= args.rest_every:
            pause = random.uniform(30, 90)
            log(f"resting {pause:.0f}s after {since_rest} files")
            time.sleep(pause)
            since_rest = 0
            state["since_rest"] = 0
            save_json(os.path.join(args.state, "download.json"), state)
        if free_gb(args.dest) < args.min_free_gb:
            raise XmaError(
                f"free space dropped to {free_gb(args.dest):.1f}GB (floor {args.min_free_gb}GB) — "
                "paused; free space or move the target, then rerun"
            )
        time.sleep(random.uniform(2.5, 6))
    # 跳过路径不会逐条落盘，收尾统一写一次，否则 skipped 永远停在 0
    save_json(os.path.join(args.state, "download.json"), state)
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0
