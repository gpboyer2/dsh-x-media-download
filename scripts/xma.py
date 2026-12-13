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

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BEARER = (
    "Bearer AAAAAAAAAAAAAAAAAAAAANRILgAAAAAAnNwIzUejRCOuH5E6I8xnZz4puTs"
    "%3D1Zv7ttfk8LF81IUq16cHjhLTvJu4FA33AGWWjCpTnA"
)

# Query ids rotate with X deploys. Override with XMA_QUERY_IDS='{"UserTweets":"..."}'
# or run `xma.py discover`. A 404 from the API means "this id is stale", not
# "the account is gone" — the message says so.
QUERY_IDS = {
    "UserByScreenName": "681MIj51w00Aj6dY0GXnHw",
    "UserTweets": "RyDU3I9VJtPF-Pnl6vrRlw",
    "UserMedia": "Ecl7YvFIuRaUPonVOHzoOA",
    "TweetResultByRestId": "8CEYnZhCp0dx9DFyyEBlbQ",
}

FEATURES = {
    "rweb_video_screen_enabled": False,
    "profile_label_improvements_pcf_label_in_post_enabled": True,
    "rweb_tipjar_consumption_enabled": True,
    "verified_phone_label_enabled": False,
    "creator_subscriptions_tweet_preview_api_enabled": True,
    "responsive_web_graphql_timeline_navigation_enabled": True,
    "responsive_web_graphql_skip_user_profile_image_extensions_enabled": False,
    "premium_content_api_read_enabled": False,
    "communities_web_enable_tweet_community_results_fetch": True,
    "c9s_tweet_anatomy_moderator_badge_enabled": True,
    "responsive_web_grok_analyze_button_fetch_trends_enabled": False,
    "responsive_web_grok_analyze_post_followups_enabled": True,
    "responsive_web_jetfuel_frame": False,
    "responsive_web_grok_share_attachment_enabled": True,
    "articles_preview_enabled": True,
    "responsive_web_edit_tweet_api_enabled": True,
    "graphql_is_translatable_rweb_tweet_is_translatable_enabled": True,
    "view_counts_everywhere_api_enabled": True,
    "longform_notetweets_consumption_enabled": True,
    "responsive_web_twitter_article_tweet_consumption_enabled": True,
    "tweet_awards_web_tipping_enabled": False,
    "responsive_web_grok_show_grok_translated_post": False,
    "responsive_web_grok_analysis_button_from_backend": False,
    "creator_subscriptions_quote_tweet_preview_enabled": False,
    "freedom_of_speech_not_reach_fetch_enabled": True,
    "standardized_nudges_misinfo": True,
    "tweet_with_visibility_results_prefer_gql_limited_actions_policy_enabled": True,
    "longform_notetweets_rich_text_read_enabled": True,
    "longform_notetweets_inline_media_enabled": True,
    "responsive_web_grok_image_annotation_enabled": True,
    "responsive_web_enhance_cards_enabled": False,
}
FIELD_TOGGLES = {"withArticlePlainText": False}

NAME_RE = re.compile(r"^@(.+)_(\d{6,25})_(\d+)\.([A-Za-z0-9]+)$")
HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")
STATUS_RE = re.compile(r"(?:x|twitter)\.com/([^/]+)/status/(\d+)")


class XmaError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# small utilities
# --------------------------------------------------------------------------
def log(msg: str) -> None:
    print(msg, flush=True)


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


def load_json(path: str, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save_json(path: str, value) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False)
    os.replace(tmp, path)


def free_gb(path: str) -> float:
    """Free space of the volume holding `path`, even if the directory does not exist yet."""
    probe = os.path.abspath(path or os.path.expanduser("~"))
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    st = os.statvfs(probe or os.path.expanduser("~"))
    return st.f_bavail * st.f_frsize / 1e9


# --------------------------------------------------------------------------
# auth: reuse the browser session (never re-implement login)
# --------------------------------------------------------------------------
def _find_ytdlp_python():
    """Another interpreter on this machine that can import yt_dlp, if any."""
    candidates = [sys.executable, "/opt/homebrew/bin/python3", "/usr/local/bin/python3",
                  "/usr/bin/python3", "python3.13", "python3.12", "python3.11", "python3.9"]
    for candidate in candidates:
        if not candidate or candidate == sys.executable:
            continue
        try:
            proc = subprocess.run([candidate, "-c", "import yt_dlp"], capture_output=True, timeout=30)
        except Exception:
            continue
        if proc.returncode == 0:
            return candidate
    return None


def _cookies_via_helper(browser: str, profile: str | None):
    """Re-run this script under an interpreter that has yt-dlp (system python often does)."""
    helper = _find_ytdlp_python()
    if not helper:
        raise XmaError(
            "reading Chrome cookies needs yt-dlp, and no interpreter here has it:\n"
            f"  {sys.executable} -m pip install -U yt-dlp\n"
            "or pass --cookies-file with a Netscape cookies.txt export."
        )
    proc = subprocess.run([helper, os.path.abspath(__file__), "--emit-cookies", browser, profile or ""],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise XmaError("cookie helper failed: " + (proc.stderr or proc.stdout).strip()[-400:])
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    return payload["cookie"], payload["ct0"]


def _cookies_from_browser(browser: str, profile: str | None):
    try:
        from yt_dlp.cookies import extract_cookies_from_browser  # type: ignore
    except ImportError:  # pragma: no cover - depends on the machine
        return _cookies_via_helper(browser, profile)
    jar = extract_cookies_from_browser(browser, profile=profile)
    pairs, values = [], {}
    for c in jar:
        domain = c.domain or ""
        if "x.com" not in domain and "twitter.com" not in domain:
            continue
        if c.name in values:
            continue
        values[c.name] = c.value
        pairs.append(f"{c.name}={c.value}")
    if "auth_token" not in values or "ct0" not in values:
        raise XmaError(
            f"no x.com auth_token/ct0 in browser profile [{browser}/{profile or 'default'}]; "
            "open x.com in that profile and log in, or pass --cookies-file."
        )
    return "; ".join(pairs), values["ct0"]


def _cookies_from_file(path: str):
    pairs, values = [], {}
    with open(os.path.expanduser(path), "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
                continue
            line = line[len("#HttpOnly_"):] if line.startswith("#HttpOnly_") else line
            fields = line.split("\t")
            if len(fields) < 7:
                continue
            values[fields[5]] = fields[6]
            pairs.append(f"{fields[5]}={fields[6]}")
    if "auth_token" not in values or "ct0" not in values:
        raise XmaError(f"{path} has no auth_token/ct0")
    return "; ".join(pairs), values["ct0"]


def resolve_auth(args):
    if getattr(args, "cookies_file", None):
        return _cookies_from_file(args.cookies_file)
    return _cookies_from_browser(getattr(args, "cookies_browser", "chrome"),
                                 getattr(args, "browser_profile", None))


# --------------------------------------------------------------------------
# GraphQL
# --------------------------------------------------------------------------
def query_id(op: str) -> str:
    override = os.environ.get("XMA_QUERY_IDS")
    if override:
        try:
            table = json.loads(override)
        except ValueError:
            table = {}
        if table.get(op):
            return table[op]
    if op not in QUERY_IDS:
        raise XmaError(f"no query id for {op}; set XMA_QUERY_IDS")
    return QUERY_IDS[op]


def gql(op: str, variables: dict, auth, timeout: int = 40, extra_headers=None) -> dict:
    cookie, ct0 = auth
    params = {
        "variables": json.dumps(variables, separators=(",", ":")),
        "features": json.dumps(FEATURES, separators=(",", ":")),
        "fieldToggles": json.dumps(FIELD_TOGGLES, separators=(",", ":")),
    }
    url = f"https://x.com/i/api/graphql/{query_id(op)}/{op}?" + urllib.parse.urlencode(params)
    headers = {
        "user-agent": UA,
        "authorization": BEARER,
        "cookie": cookie,
        "x-csrf-token": ct0,
        "referer": "https://x.com/",
        "accept": "*/*",
    }
    headers.update(extra_headers or {})
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")[:300]
        if exc.code in (401, 403):
            raise XmaError(
                f"X session rejected the request (HTTP {exc.code}) — cookies expired or "
                f"the account is restricted. Re-login in Chrome and retry. Body: {body}"
            ) from exc
        if exc.code == 429:
            reset = (exc.headers or {}).get("x-rate-limit-reset")
            raise RateLimited(reset) from exc
        if exc.code == 404:
            raise XmaError(
                f"{op} returned 404: its query id is stale. Refresh the table with "
                f"`xma.py discover`, set XMA_QUERY_IDS, or copy the id from the "
                f"browser's Network tab. Body: {body}"
            ) from exc
        raise XmaError(f"{op} failed (HTTP {exc.code}): {body}") from exc
    except urllib.error.URLError as exc:
        raise XmaError(f"network error talking to x.com: {exc.reason}") from exc


class RateLimited(RuntimeError):
    def __init__(self, reset):
        super().__init__("429")
        self.reset = reset

    def wait_seconds(self, base: int = 20, jitter: int = 40) -> float:
        wait = 0
        if self.reset and str(self.reset).isdigit():
            wait = max(0, int(self.reset) - int(time.time()))
        return wait + random.uniform(base, base + jitter)


# --------------------------------------------------------------------------
# timeline parsing
# --------------------------------------------------------------------------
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


def media_of(tweet: dict):
    legacy = tweet.get("legacy") or {}
    entities = legacy.get("extended_entities") or legacy.get("entities") or {}
    out = []
    for m in entities.get("media", []) or []:
        entry = media_entry(m)
        if entry:
            out.append(entry)
    return out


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


# --------------------------------------------------------------------------
# state
# --------------------------------------------------------------------------
def state_paths(state_dir: str):
    return {
        "dir": state_dir,
        "state": os.path.join(state_dir, "state.json"),
        "tweets": os.path.join(state_dir, "tweets.jsonl"),
        "failures": os.path.join(state_dir, "failures.jsonl"),
    }


def load_state(state_dir: str) -> dict:
    paths = state_paths(state_dir)
    return load_json(paths["state"], {
        "handle": None, "user_id": None, "cursor": None, "done": False,
        "pages": 0, "tweets": 0, "media": 0, "zero_streak": 0,
        "media_count": None, "statuses": None, "followers": None,
        "own_media_done": False, "rate_limited": 0,
    })


def read_tweets(state_dir: str):
    path = state_paths(state_dir)["tweets"]
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def append_tweets(state_dir: str, records) -> None:
    path = state_paths(state_dir)["tweets"]
    os.makedirs(state_dir, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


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
def download_one(url: str, path: str) -> int:
    part = path + ".part"
    req = urllib.request.Request(url, headers={"user-agent": UA, "accept": "*/*",
                                               "referer": "https://x.com/"})
    total = 0
    with urllib.request.urlopen(req, timeout=180) as resp, open(part, "wb") as fh:
        while True:
            chunk = resp.read(262144)
            if not chunk:
                break
            fh.write(chunk)
            total += len(chunk)
        fh.flush()
        os.fsync(fh.fileno())
    if total == 0:
        os.remove(part)
        raise XmaError("empty response body")
    os.replace(part, path)
    return total


def existing_pairs(dest: str):
    """(tweet_id, index) already on disk — the handle prefix is ignored on purpose.

    Authors rename themselves; the same media then shows up under a different
    `@handle_tweetId_index` name. Deduping by the pair keeps one copy.
    """
    pairs = set()
    if not os.path.isdir(dest):
        return pairs
    for fn in os.listdir(dest):
        if fn.startswith("._") or fn.endswith(".part"):
            continue
        m = NAME_RE.match(fn)
        if m:
            pairs.add((m.group(2), int(m.group(3))))
    return pairs


def _find_same_content(dest: str, path: str):
    """Return an existing identical file (different name) or None."""
    size = os.path.getsize(path)
    digest = _md5(path)
    for fn in os.listdir(dest):
        if fn.startswith("._") or fn.endswith(".part") or not NAME_RE.match(fn):
            continue
        other = os.path.join(dest, fn)
        if os.path.abspath(other) == os.path.abspath(path):
            continue
        if os.path.getsize(other) != size:
            continue
        if _md5(other) == digest:
            return fn
    return None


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
def _md5(path: str, chunk: int = 1 << 20) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def _dedupe_file(state_dir: str) -> str:
    return os.path.join(state_dir, "dedupe.json")


def load_dedupe(state_dir: str) -> dict:
    return load_json(_dedupe_file(state_dir), {}) or {}


def save_dedupe(state_dir: str, mapping: dict) -> None:
    save_json(_dedupe_file(state_dir), mapping)


def find_content_duplicates(dest: str):
    """Group files by (size, md5). Returns [(keep, [extra...])] with keep = oldest."""
    by_size = {}
    for fn in os.listdir(dest):
        if fn.startswith("._") or fn.endswith(".part") or not NAME_RE.match(fn):
            continue
        by_size.setdefault(os.path.getsize(os.path.join(dest, fn)), []).append(fn)
    groups = []
    for size, names in by_size.items():
        if len(names) < 2:
            continue
        by_hash = {}
        for fn in names:
            by_hash.setdefault(_md5(os.path.join(dest, fn)), []).append(fn)
        for names2 in by_hash.values():
            if len(names2) < 2:
                continue
            names2.sort(key=lambda f: os.stat(os.path.join(dest, f)).st_mtime)
            groups.append((names2[0], names2[1:]))
    return groups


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
