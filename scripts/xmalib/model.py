"""数据模型：推文 → 记录、媒体挑选、时间线解析。纯函数，不碰网络与磁盘。
@module xmalib.model"""

from __future__ import annotations


import re

from .const import STATUS_RE



def safe_handle(handle: str) -> str:
    """Filesystem-safe author handle; must match the userscript's naming."""
    return re.sub(r"[^A-Za-z0-9_.-]", "_", handle or "unknown")


def parse_target(text: str) -> str:
    """Accept a bare handle, an @handle, or any x.com profile URL."""
    t = (text or "").strip()
    if not t:
        raise XmaError("empty target: pass a handle or https://x.com/<handle>/all")
    m = STATUS_RE.search(t)
    if m:
        return m.group(1)
    if "x.com/" in t or "twitter.com/" in t:
        tail = t.split("://", 1)[-1].split("/", 1)[-1]
        t = tail.split("/")[0].split("?")[0]
    return t.lstrip("@")


def media_name(handle: str, tweet_id: str, index: int, ext: str) -> str:
    return f"@{safe_handle(handle)}_{tweet_id}_{index}.{ext}"


def unwrap(obj):
    if not isinstance(obj, dict):
        return {}
    if isinstance(obj.get("tweet"), dict):
        return obj["tweet"]
    return obj


def author_of(tweet: dict):
    user = (((tweet.get("core") or {}).get("user_results") or {}).get("result") or {})
    if user.get("__typename") == "UserUnavailable":
        return "", ""
    legacy = user.get("legacy") or {}
    core = user.get("core") or {}
    return (legacy.get("screen_name") or core.get("screen_name") or "",
            legacy.get("name") or core.get("name") or "")


def best_video(variants):
    best, best_rate = None, -1
    for v in variants or []:
        if v.get("content_type") != "video/mp4":
            continue
        rate = v.get("bitrate") or 0
        if rate > best_rate:
            best, best_rate = v, rate
    return best


def media_of(tweet: dict):
    legacy = tweet.get("legacy") or {}
    entities = legacy.get("extended_entities") or legacy.get("entities") or {}
    out = []
    for m in entities.get("media", []) or []:
        entry = media_entry(m)
        if entry:
            out.append(entry)
    return out


def parse_page(payload: dict):
    """Return (tweets, bottom_cursor, terminated) from a UserTweets/UserMedia page."""
    tweets, bottom, terminated = [], None, False
    try:
        result = payload["data"]["user"]["result"]
        timeline = result.get("timeline_v2") or result.get("timeline")
        instructions = timeline["timeline"]["instructions"]
    except (KeyError, TypeError):
        return tweets, None, True
    for ins in instructions:
        if ins.get("type") == "TimelineTerminateTimeline":
            terminated = True
        for entry in ins.get("entries", []) or []:
            content = entry.get("content", {})
            if content.get("entryType") == "TimelineTimelineCursor" and content.get("cursorType") == "Bottom":
                bottom = content.get("value")
            candidates = [(content.get("itemContent") or {})]
            for item in content.get("items", []) or []:
                candidates.append(((item.get("item") or {}).get("itemContent") or {}))
            for item in candidates:
                res = (item.get("tweet_results") or {}).get("result")
                if res:
                    tweets.append(res)
    return tweets, bottom, terminated


def tweet_record(result: dict):
    """Normalise one timeline item; retweets collapse onto the original tweet."""
    tweet = unwrap(result)
    if not tweet or tweet.get("__typename") == "TweetTombstone":
        return None
    legacy = tweet.get("legacy") or {}
    outer_id = tweet.get("rest_id") or legacy.get("id_str")
    retweeted = (legacy.get("retweeted_status_result") or {}).get("result")
    if retweeted:
        original = unwrap(retweeted)
        original_legacy = original.get("legacy") or {}
        tweet_id = original.get("rest_id") or original_legacy.get("id_str")
        handle, name = author_of(original)
        record = {
            "tweet_id": tweet_id,
            "handle": handle,
            "name": name,
            "media": media_with_card(original),
            "created_at": original_legacy.get("created_at"),
            "is_retweet": True,
            "outer_id": outer_id,
            "outer_handle": author_of(tweet)[0],
            "text": (original_legacy.get("full_text") or "")[:200],
        }
    else:
        tweet_id = outer_id
        handle, name = author_of(tweet)
        record = {
            "tweet_id": tweet_id,
            "handle": handle,
            "name": name,
            "media": media_with_card(tweet),
            "created_at": legacy.get("created_at"),
            "is_retweet": False,
            "outer_id": None,
            "outer_handle": None,
            "text": (legacy.get("full_text") or "")[:200],
        }
    return record if tweet_id else None
