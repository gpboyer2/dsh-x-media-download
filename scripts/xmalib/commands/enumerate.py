"""枚举：UserTweets 分页、本人 /media、页面上的帖子补齐入口。

@module xmalib.commands.enumerate
"""

from __future__ import annotations

import json
import os
import random
import time

from ..errors import RateLimited, XmaError
from ..model import media_name, parse_page, parse_target, tweet_record
from ..net import gql, resolve_auth
from ..store import (append_tweets, free_gb, load_state, log, read_tweets, save_json, state_paths)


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
