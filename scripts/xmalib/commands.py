"""CLI 子命令：每个命令只做参数校验、调用公共库、打印结果。

@module xmalib.commands
"""

from __future__ import annotations

import base64
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.parse

from .const import NAME_RE, UA
from .errors import RateLimited, XmaError
from .media import _find_same_content, download_one, find_content_duplicates
from .model import media_name, parse_page, parse_target, tweet_record
from .net import gql, resolve_auth
from .store import (append_tweets, existing_pairs, free_gb, fresh_counters, load_dedupe, load_json,
                    load_state, log, read_tweets, save_dedupe, save_json, state_paths)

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


PAGE_IDS_JS = """(function(){var out=[];var seen={};
document.querySelectorAll('article').forEach(function(a){
  var ls=a.querySelectorAll('a[href*="/status/"]');
  for(var i=0;i<ls.length;i++){var m=(ls[i].getAttribute('href')||'').match(/status\\/(\\d+)/);
    if(m){if(!seen[m[1]]){seen[m[1]]=1;out.push(m[1])}break}}
});
return JSON.stringify(out)})()"""


def write_tweets(state_dir: str, rows) -> None:
    """Rewrite the whole tweets file atomically (needed when old rows get upgraded)."""
    path = state_paths(state_dir)["tweets"]
    os.makedirs(state_dir, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for rec in rows:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def resolve_user(handle: str, auth) -> dict:
    data = gql("UserByScreenName", {"screen_name": handle, "withSafetyModeUserFields": True}, auth)
    try:
        user = data["data"]["user"]["result"]
    except (KeyError, TypeError):
        raise XmaError(f"user @{handle} not found (or the account is suspended)")
    legacy = user.get("legacy") or {}
    return {
        "user_id": user.get("rest_id"),
        "media_count": legacy.get("media_count"),
        "statuses": legacy.get("statuses_count"),
        "followers": legacy.get("followers_count"),
        "screen_name": legacy.get("screen_name") or handle,
    }


def merge_page_records(by_id: dict, seen: set, records):
    """Fold one page of records into the state; upgrade rows that gained media.

    Older runs stored a record before link cards counted as media, so a re-page is the
    only way those rows can pick the card image up. Returns (new_records, upgraded).
    """
    new, upgraded = [], 0
    for rec in records:
        if not rec:
            continue
        tid = rec["tweet_id"]
        if tid in seen:
            old = by_id.get(tid)
            if old is not None and not old.get("media") and rec["media"]:
                old["media"] = rec["media"]
                upgraded += 1
            continue
        seen.add(tid)
        by_id[tid] = rec
        new.append(rec)
    return new, upgraded


def page_all(state_dir: str, auth, max_pages: int = 0, pace=(5, 9)) -> dict:
    """Page UserTweets by Bottom cursor until three empty pages or a repeat cursor."""
    st = load_state(state_dir)
    rows = read_tweets(state_dir)
    by_id = {r["tweet_id"]: r for r in rows}
    seen = set(by_id)
    pages_this_run = 0
    while True:
        if max_pages and pages_this_run >= max_pages:
            break
        try:
            payload = gql("UserTweets", {
                "userId": st["user_id"], "count": 40, "cursor": st.get("cursor") or "",
                "includePromotedContent": False,
                "withQuickPromoteEligibilityTweetFields": False,
                "withVoice": False, "withV2Timeline": True,
            }, auth)
        except RateLimited as exc:
            wait = exc.wait_seconds()
            st["rate_limited"] = st.get("rate_limited", 0) + 1
            save_json(state_paths(state_dir)["state"], st)
            log(f"429 rate limited — sleeping {wait:.0f}s (reset={exc.reset})")
            if st["rate_limited"] > 8:
                raise XmaError("rate limited too many times in a row; stop and retry later")
            time.sleep(wait)
            continue
        tweets, bottom, terminated = parse_page(payload)
        new, upgraded = merge_page_records(
            by_id, seen, (tweet_record(res) for res in tweets))
        if upgraded:
            write_tweets(state_dir, list(by_id.values()))
            log(f"upgraded {upgraded} existing record(s) with a link-card image")
        else:
            append_tweets(state_dir, new)
        st["pages"] += 1
        pages_this_run += 1
        st["tweets"] = len(seen)
        st["media"] = st.get("media", 0) + sum(len(r["media"]) for r in new)
        st["cursor"] = bottom
        st["zero_streak"] = st["zero_streak"] + 1 if not new else 0
        save_json(state_paths(state_dir)["state"], st)
        log(f"page {st['pages']}: entries={len(tweets)} new={len(new)} "
            f"tweets={st['tweets']} media={st['media']} empty_streak={st['zero_streak']}")
        if terminated or not bottom or st["zero_streak"] >= 3:
            st["done"] = True
            save_json(state_paths(state_dir)["state"], st)
            break
        time.sleep(random.uniform(*pace))
    return st


def page_own_media(state_dir: str, auth) -> int:
    """The profile's own media tab; pinned/older posts never show up in UserTweets."""
    st = load_state(state_dir)
    if st.get("own_media_done"):
        return 0
    try:
        payload = gql("UserMedia", {
            "userId": st["user_id"], "count": 40, "cursor": "",
            "includePromotedContent": False, "withClientEventToken": False,
            "withBirdwatchNotes": False, "withVoice": False, "withV2Timeline": True,
        }, auth)
    except RateLimited as exc:
        time.sleep(exc.wait_seconds())
        payload = gql("UserMedia", {
            "userId": st["user_id"], "count": 40, "cursor": "",
            "includePromotedContent": False, "withClientEventToken": False,
            "withBirdwatchNotes": False, "withVoice": False, "withV2Timeline": True,
        }, auth)
    tweets, _bottom, _terminated = parse_page(payload)
    seen = {r["tweet_id"] for r in read_tweets(state_dir)}
    new = []
    for res in tweets:
        rec = tweet_record(res)
        if not rec or rec["tweet_id"] in seen:
            continue
        rec["own_media"] = True
        seen.add(rec["tweet_id"])
        new.append(rec)
    append_tweets(state_dir, new)
    st["own_media_done"] = True
    st["tweets"] = len(seen)
    st["media"] = st.get("media", 0) + sum(len(r["media"]) for r in new)
    save_json(state_paths(state_dir)["state"], st)
    log(f"own media: +{len(new)} tweets, +{sum(len(r['media']) for r in new)} media")
    return len(new)


def disk_index(dest: str, scan_dirs) -> set:
    """Filenames already present (target dir plus any extra directories)."""
    names = set()
    for d in [dest] + list(scan_dirs or []):
        if not d or not os.path.isdir(os.path.expanduser(d)):
            continue
        for fn in os.listdir(os.path.expanduser(d)):
            if not fn.startswith("._"):
                names.add(fn)
    return names


def plan_summary(state_dir: str, dest: str, scan_dirs, free_path=None) -> dict:
    rows = read_tweets(state_dir)
    present = disk_index(dest, scan_dirs)
    media = [(r, i, m) for r in rows for i, m in enumerate(r["media"], 1)]
    kinds = {}
    for _r, _i, m in media:
        kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
    missing = [(r, i, m) for r, i, m in media
               if media_name(r["handle"], r["tweet_id"], i, m["ext"]) not in present]
    video_bytes = sum((m.get("bitrate") or 0) * (m.get("duration") or 0) / 8000
                      for _r, _i, m in missing if m["kind"] in ("video", "gif"))
    photo_bytes = sum(1.2e6 for _r, _i, m in missing if m["kind"] == "photo")
    card_bytes = sum(2e5 for _r, _i, m in missing if m["kind"] == "card")
    free = free_gb(free_path or dest or os.path.expanduser("~"))
    return {
        "tweets": len(rows),
        "tweets_with_media": sum(1 for r in rows if r["media"]),
        "retweets": sum(1 for r in rows if r["is_retweet"]),
        "media": len(media),
        "kinds": kinds,
        "cards": kinds.get("card", 0),
        "already_on_disk": len(media) - len(missing),
        "missing": len(missing),
        "estimate_gb": round((video_bytes + photo_bytes + card_bytes) / 1e9, 2),
        "free_gb": round(free, 1),
    }


def harvest_from_tab(state_dir: str, dest: str, url_contains: str, auth, pace=(1.0, 2.0)) -> int:
    target = _osascript(FIND_TAB.replace("{needle}", url_contains))
    if not target:
        target = _osascript(FIND_TAB.replace("{needle}", "x.com"))
    if not target:
        return -1
    window, tab = target.split(",")
    esc = PAGE_IDS_JS.replace("\\", "\\\\").replace('"', '\\"')
    raw = _osascript(f'tell application id "com.google.Chrome" to tell window {window} '
                     f'to execute tab {tab} javascript "{esc}"')
    try:
        ids = json.loads(raw or "[]")
    except ValueError:
        ids = []
    if not ids:
        return 0
    seen = {r["tweet_id"] for r in read_tweets(state_dir)}
    added = []
    for tid in ids:
        if tid in seen:
            continue
        try:
            data = gql("TweetResultByRestId", {
                "tweetId": tid, "withCommunity": False,
                "includePromotedContent": False, "withVoice": False}, auth)
            rec = tweet_record(data["data"]["tweetResult"]["result"])
        except Exception as exc:  # 单条失败不影响整轮
            log(f"harvest skip {tid}: {exc}")
            continue
        if not rec:
            continue
        seen.add(rec["tweet_id"])
        rec["harvested"] = True
        added.append(rec)
        time.sleep(random.uniform(*pace))
    if added:
        append_tweets(state_dir, added)
        st = load_state(state_dir)
        st["tweets"] = len(seen)
        st["media"] = st.get("media", 0) + sum(len(r["media"]) for r in added)
        save_json(state_paths(state_dir)["state"], st)
    log(f"harvest: page_ids={len(ids)} new={len(added)}")
    return len(added)


def cmd_harvest(args) -> int:
    auth = resolve_auth(args)
    added = harvest_from_tab(args.state, args.dest, args.url_contains, auth)
    if added < 0:
        if args.allow_missing:
            print(json.dumps({"added": 0, "reason": "no-tab"}, ensure_ascii=False))
            return 0
        raise XmaError("没有找到已打开的 X 标签页；先打开该账号主页，或用 --allow-missing 跳过")
    print(json.dumps({"added": added}, ensure_ascii=False))
    return 0


def cmd_plan(args) -> int:
    handle = parse_target(args.handle)
    auth = resolve_auth(args)
    os.makedirs(args.state, exist_ok=True)
    st = load_state(args.state)
    if st.get("user_id") and st.get("handle") not in (None, handle):
        raise XmaError(f"state dir {args.state} belongs to @{st['handle']}, not @{handle}")
    if not st.get("user_id"):
        info = resolve_user(handle, auth)
        st.update(info)
        st["handle"] = handle
        save_json(state_paths(args.state)["state"], st)
        log(f"@{handle}: id={info['user_id']} statuses={info['statuses']} "
            f"own_media={info['media_count']} followers={info['followers']}")
    if args.refresh or not st.get("done"):
        st = page_all(args.state, auth, max_pages=args.max_pages)
    if not args.no_own_media:
        page_own_media(args.state, auth)
    summary = plan_summary(args.state, args.dest, args.scan, free_path=args.dest)
    summary["handle"] = handle
    summary["user_id"] = st.get("user_id")
    summary["profile_media_count"] = st.get("media_count")
    summary["profile_statuses"] = st.get("statuses")
    summary["pages"] = st.get("pages")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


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


def cmd_verify(args) -> int:
    files = [f for f in os.listdir(args.dest) if not f.startswith("._") and not f.endswith(".part")]
    videos = [f for f in files if f.lower().endswith(".mp4")]
    images = [f for f in files if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".gif"))]
    bad = []

    def check_video(path):
        proc = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                               "format=duration:stream=codec_name,width,height",
                               "-of", "json", path], capture_output=True, text=True)
        if proc.returncode != 0:
            return False, proc.stderr.strip()[:160]
        data = json.loads(proc.stdout or "{}")
        duration = float((data.get("format") or {}).get("duration") or 0)
        stream = (data.get("streams") or [{}])[0]
        return duration > 0, f"{stream.get('codec_name')} {stream.get('width')}x{stream.get('height')} {duration:.1f}s"

    def check_image(path):
        proc = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", path],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            return False, proc.stderr.strip()[:160]
        width = height = 0
        for line in proc.stdout.splitlines():
            if "pixelWidth" in line:
                width = int(line.split(":")[1])
            if "pixelHeight" in line:
                height = int(line.split(":")[1])
        return width > 0 and height > 0, f"{width}x{height}"

    sample = []
    for group, fn in ((videos, check_video), (images, check_image)):
        take = min(args.sample, len(group))
        sample.extend((fn, f) for f in random.sample(group, take))
    for fn, name in sample:
        ok, info = fn(os.path.join(args.dest, name))
        if not ok:
            bad.append({"name": name, "error": info})
        log(("OK  " if ok else "BAD ") + f"{name} :: {info}")
    print(json.dumps({"files": len(files), "videos": len(videos), "images": len(images),
                      "checked": len(sample), "bad": bad}, ensure_ascii=False))
    return 1 if bad else 0


def _osascript(script: str) -> str:
    proc = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    if proc.returncode != 0:
        raise XmaError(f"osascript failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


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
        js = INJECT_JS.replace("{b64}", b64).replace('"', '\\"')
        target = _osascript(FIND_TAB.replace("{needle}", args.url_contains))
        if not target:
            # localStorage 是同源共享的：没开这个账号的页面，也可以写进任意一个 X 标签页
            target = _osascript(FIND_TAB.replace("{needle}", "x.com"))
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
        count = _osascript(
            f'tell application id "com.google.Chrome" to tell window {window} '
            f'to execute tab {tab} javascript "{js}"'
        )
        injected += int(count or 0)
        log(f"chunk {start // args.chunk + 1}: +{count} (total {injected})")
    print(json.dumps({"injected": injected, "chunks": (len(ids) + args.chunk - 1) // args.chunk,
                      "records": len(ids)}, ensure_ascii=False))
    return 0


def cmd_discover(args) -> int:
    """Best effort: pull query ids out of the client-web bundles the page loads."""
    auth = resolve_auth(args)
    cookie, _ct0 = auth
    try:
        req = urllib.request.Request(f"https://x.com/{args.handle or 'x'}/all",
                                     headers={"user-agent": UA, "cookie": cookie,
                                              "accept": "text/html"})
        with urllib.request.urlopen(req, timeout=40) as resp:
            html = resp.read().decode("utf-8", "ignore")
    except Exception as exc:
        raise XmaError(f"could not load the profile page: {exc}") from exc
    scripts = sorted(set(re.findall(r"https://abs\.twimg\.com/[^\"']*?\.js", html)))
    found = {}
    for url in scripts:
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"user-agent": UA}),
                                        timeout=40) as resp:
                text = resp.read().decode("utf-8", "ignore")
        except Exception:
            continue
        for op, qid in re.findall(r'queryId:"([^"]+)",operationName:"([A-Za-z0-9_]+)"', text):
            found.setdefault(qid, op)
    table = {op: qid for qid, op in found.items()}
    print(json.dumps({"scripts": len(scripts), "found": table}, ensure_ascii=False, indent=2))
    if not table:
        raise XmaError(
            "no query ids found in the page bundles — X serves them from the hydrated "
            "client only. Copy them from DevTools → Network (filter: graphql), then set "
            "XMA_QUERY_IDS='{\"UserTweets\":\"...\"}'"
        )
    return 0
