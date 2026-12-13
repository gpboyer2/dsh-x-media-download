#!/usr/bin/env python3
"""xma — X (Twitter) media archive toolkit.

One CLI, five verbs, one shared state directory:

    plan      resolve the account, page the whole /all timeline, add the
              account's own media timeline, and report what is missing
    download  serial, resumable download of everything still missing
    records   rebuild the userscript record table (xmd_records_v1) from disk
    verify    ffprobe / sips spot-check of the files on disk
    inject    write that record table into the open X tab (macOS, AppleScript)
    discover  try to read the current GraphQL query ids out of X's bundles

Design rules baked in (they are the scars of earlier runs, see SKILL.md):

  * the timeline is paged by Bottom cursor, never by scrolling the page;
  * retweets resolve to the ORIGINAL tweet (author + id + media);
  * photos are fetched with ``name=orig`` and keep their real extension;
  * videos take the highest-bitrate mp4 variant;
  * every file lands as ``.part`` and is renamed only after a full write;
  * 401/403 from x.com means "session dead, stop"; 403 from twimg.com means
    "this asset is gone, record a failure and keep going";
  * a 429 waits for ``x-rate-limit-reset`` plus 20-60 s of jitter.

Only the standard library is required; ``yt-dlp`` is used lazily to decrypt
the browser's cookies, and ``ffprobe`` / ``sips`` only for ``verify``.
"""

from __future__ import annotations

from xmalib.const import UA, BEARER, QUERY_IDS, FEATURES, FIELD_TOGGLES, NAME_RE, HANDLE_RE, STATUS_RE
from xmalib.errors import XmaError, RateLimited
from xmalib.model import (safe_handle, parse_target, media_name, unwrap, author_of, best_video,
                          media_of, parse_page, tweet_record)
from xmalib.store import (load_json, save_json, free_gb, state_paths, load_state, read_tweets,
                          append_tweets, existing_pairs, _dedupe_file, load_dedupe, save_dedupe, log)
from xmalib.net import (query_id, gql, resolve_auth, _cookies_from_browser, _cookies_from_file,
                        _cookies_via_helper, _find_ytdlp_python)
from xmalib.media import _md5, find_content_duplicates, _find_same_content, download_one

import argparse
import base64
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


# Query ids rotate with X deploys. Override with XMA_QUERY_IDS='{"UserTweets":"..."}'
# or run `xma.py discover`. A 404 from the API means "this id is stale", not
# "the account is gone" — the message says so.






# --------------------------------------------------------------------------
# small utilities
# --------------------------------------------------------------------------














# --------------------------------------------------------------------------
# auth: reuse the browser session (never re-implement login)
# --------------------------------------------------------------------------










# --------------------------------------------------------------------------
# GraphQL
# --------------------------------------------------------------------------






# --------------------------------------------------------------------------
# timeline parsing
# --------------------------------------------------------------------------






def media_entry(m: dict):
    """One X media object (photo / video / animated_gif) in our shape."""
    kind = m.get("type")
    info = m.get("original_info") or {}
    if kind == "photo":
        url = m.get("media_url_https", "")
        ext = url.rsplit(".", 1)[-1].lower() if "." in url else "jpg"
        if ext not in ("jpg", "jpeg", "png", "webp", "gif"):
            ext = "jpg"
        return {
            "kind": "photo",
            "ext": ext,
            # name=orig keeps the uploaded bytes; forcing format=jpg would
            # re-encode PNG screenshots.
            "url": url + "?name=orig",
            "width": info.get("width"),
            "height": info.get("height"),
        }
    if kind in ("video", "animated_gif"):
        info_video = m.get("video_info") or {}
        variant = best_video(info_video.get("variants"))
        if not variant:
            return None
        return {
            "kind": "video" if kind == "video" else "gif",
            "ext": "mp4",
            "url": variant["url"],
            "bitrate": variant.get("bitrate"),
            "duration": info_video.get("duration_millis"),
            "width": info.get("width"),
            "height": info.get("height"),
        }
    return None




# Link cards (a tweet that only links out, e.g. to Patreon) still show a picture on
# the page. It is not tweet media, so the userscript never downloads it and the page
# button stays blue forever — users read that as "you missed one". Archive it too.
CARD_IMAGE_KEYS = (
    "photo_image_full_size_original",   # summary / summary_large_image
    "player_image_original",            # player / promo_video_convo (video cards)
    "thumbnail_image_original",
    "summary_photo_image_original",
)


def _card_binding(card: dict, key: str):
    for b in card.get("binding_values") or []:
        if b.get("key") == key:
            return b.get("value") or {}
    return None


def card_media_of(tweet: dict):
    """The link-card preview image of a tweet, if it has one."""
    card = (tweet.get("card") or {}).get("legacy") or {}
    if not card:
        return None
    for key in CARD_IMAGE_KEYS:
        value = _card_binding(card, key) or {}
        url = (value.get("image_value") or {}).get("url")
        if not url:
            continue
        # Card URLs already carry ?format=jpg&name=orig; keep them verbatim and only
        # read the format back out for the file extension.
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        ext = (query.get("format") or ["jpg"])[0].lower()
        if ext not in ("jpg", "jpeg", "png", "webp"):
            ext = "jpg"
        domain = (_card_binding(card, "domain") or {}).get("string_value") or ""
        return {
            "kind": "card",
            "ext": "jpg" if ext == "jpeg" else ext,
            "url": url,
            "card_name": card.get("name") or "",
            "domain": domain,
        }
    # Newer posts use a single `unified_card` blob whose picture (and sometimes the
    # video itself) hides inside JSON: {"media_entities": {"3_123": {...}}}.
    unified = (_card_binding(card, "unified_card") or {}).get("string_value")
    if unified:
        try:
            payload = json.loads(unified)
        except ValueError:
            payload = {}
        for media in (payload.get("media_entities") or {}).values():
            entry = media_entry(media)
            if entry:
                entry["card_name"] = card.get("name") or "unified_card"
                entry["domain"] = (_card_binding(card, "domain") or {}).get("string_value") or ""
                return entry
    return None


def media_with_card(tweet: dict):
    """Tweet media; falls back to the link-card image only when there is none."""
    media = media_of(tweet)
    if media:
        return media
    card = card_media_of(tweet)
    return [card] if card else []






# --------------------------------------------------------------------------
# state
# --------------------------------------------------------------------------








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


# --------------------------------------------------------------------------
# plan
# --------------------------------------------------------------------------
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


# --------------------------------------------------------------------------
# download
# --------------------------------------------------------------------------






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
    state = load_json(os.path.join(args.state, "download.json"),
                      {"files": 0, "bytes": 0, "skipped": 0, "failed": 0})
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
    print(json.dumps(state, ensure_ascii=False, indent=2))
    return 0



# --------------------------------------------------------------------------
# content dedupe
# --------------------------------------------------------------------------
# The same picture gets posted again and again under different tweets (different
# media ids, identical bytes). One file per tweet is the naming rule, but the
# user does not want eight copies of one photo: keep the earliest file and let
# the later tweets point at it through dedupe.json.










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


# --------------------------------------------------------------------------
# records / verify / inject
# --------------------------------------------------------------------------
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
        records[tweet_id] = {
            "tweetId": tweet_id, "handle": ref["name"].split("_")[0].lstrip("@"),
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
document.title='XMD '+n+' new / '+Object.keys(cur).length+' total';
return n})()"""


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


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def add_auth(p):
    p.add_argument("--cookies-browser", default="chrome", help="browser to read the session from")
    p.add_argument("--browser-profile", default=None, help="Chrome profile name, e.g. 'Default'")
    p.add_argument("--cookies-file", default=None, help="Netscape cookies.txt instead of a browser")


def build_parser():
    p = argparse.ArgumentParser(prog="xma", description="X media archive toolkit")
    sub = p.add_subparsers(dest="cmd", required=True)

    plan = sub.add_parser("plan", help="enumerate the account and report what is missing")
    plan.add_argument("handle", help="handle, @handle, or https://x.com/<handle>/all")
    plan.add_argument("--state", default="~/.dsh/plugin-state/x-media-download",
                      help="state directory (never /tmp)")
    plan.add_argument("--dest", default="~/Downloads", help="download target directory")
    plan.add_argument("--scan", action="append", default=[],
                      help="extra directory to treat as already downloaded (repeatable)")
    plan.add_argument("--max-pages", type=int, default=0, help="0 = page to the bottom")
    plan.add_argument("--refresh", action="store_true", help="re-page from the newest even if done")
    plan.add_argument("--no-own-media", action="store_true", help="skip the /media timeline")
    add_auth(plan)
    plan.set_defaults(func=cmd_plan)

    dl = sub.add_parser("download", help="download everything still missing")
    dl.add_argument("--state", default="~/.dsh/plugin-state/x-media-download")
    dl.add_argument("--dest", required=True)
    dl.add_argument("--skip-ids", default=None,
                    help="file with tweet ids already downloaded elsewhere (one per line)")
    dl.add_argument("--retries", type=int, default=3)
    dl.add_argument("--rest-every", type=int, default=40)
    dl.add_argument("--min-free-gb", type=float, default=15.0)
    dl.add_argument("--dedupe-content", action="store_true",
                    help="相同内容的图片只保留一份，后来的推文指向已有文件")
    dl.set_defaults(func=cmd_download)

    rec = sub.add_parser("records", help="rebuild xmd_records_v1 from the files on disk")
    rec.add_argument("--dest", required=True)
    rec.add_argument("--out", default="~/.dsh/plugin-state/x-media-download/records.json")
    rec.add_argument("--state", default="~/.dsh/plugin-state/x-media-download")
    rec.set_defaults(func=cmd_records)

    dd = sub.add_parser("dedupe", help="fold byte-identical files into the earliest copy")
    dd.add_argument("--dest", required=True)
    dd.add_argument("--state", default="~/.dsh/plugin-state/x-media-download")
    dd.add_argument("--apply", action="store_true", help="真的删（默认只报告）")
    dd.set_defaults(func=cmd_dedupe)

    ver = sub.add_parser("verify", help="spot-check downloaded media")
    ver.add_argument("--dest", required=True)
    ver.add_argument("--sample", type=int, default=16)
    ver.set_defaults(func=cmd_verify)

    inj = sub.add_parser("inject", help="write records into the open X tab (macOS)")
    inj.add_argument("--records", required=True)
    inj.add_argument("--url-contains", required=True, help="substring of the profile tab URL")
    inj.add_argument("--chunk", type=int, default=70)
    inj.add_argument("--allow-missing", action="store_true",
                     help="没有打开的 X 标签页时不报错，只回 injected=0（后台流水线用）")
    inj.set_defaults(func=cmd_inject)

    disc = sub.add_parser("discover", help="try to read current GraphQL query ids")
    disc.add_argument("handle", nargs="?", default=None)
    add_auth(disc)
    disc.set_defaults(func=cmd_discover)
    return p


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) >= 2 and argv[0] == "--emit-cookies":
        # internal: print the session as JSON so another interpreter can reuse it
        cookie, ct0 = _cookies_from_browser(argv[1], argv[2] or None)
        print(json.dumps({"cookie": cookie, "ct0": ct0}))
        return 0
    parser = build_parser()
    args = parser.parse_args(argv)
    for attr in ("state", "dest", "out", "records", "skip_ids"):
        if getattr(args, attr, None):
            setattr(args, attr, os.path.expanduser(getattr(args, attr)))
    try:
        return args.func(args)
    except XmaError as exc:
        print(f"xma: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("xma: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
