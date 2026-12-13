"""数据模型：推文 → 记录、媒体挑选、时间线解析。纯函数，不碰网络与磁盘。
@module xmalib.model"""

from __future__ import annotations

from .errors import XmaError

import json
import re
import urllib.parse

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


def media_with_card(tweet: dict):
    """Tweet media; falls back to the link-card image only when there is none."""
    media = media_of(tweet)
    if media:
        return media
    card = card_media_of(tweet)
    return [card] if card else []
